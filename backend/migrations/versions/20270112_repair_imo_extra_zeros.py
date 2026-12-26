"""Repair the stored IMO numbers that were sent with two extra zeros (921525600 is 9215256).

The same rule as app.utils.mmsi_mid.read_imo: nine digits that end in 00, and the first seven pass the check
digit. Every other wrong number stays as it is. So does one whose repaired number already belongs to a record of
another size, because one of the two then sends a number that is not its own. The log lists those ships.

vessel_identities joins the records of one ship, also of ships that no longer send anything. It gets the repaired
numbers too, in place of the wrong ones. Old values are kept in data_repair_undo.

Revision ID: repair_imo_extra_zeros
Revises: add_vessel_draft_history
Create Date: 2026-12-26
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "repair_imo_extra_zeros"
down_revision: Union[str, None] = "add_vessel_draft_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

# Parts of data_repair_undo ('vessels' is the one of repair_vessel_drafts)
_SHIPS, _REPLACED, _WRITTEN = "vessels.imo", "vessel_identities.replaced", "vessel_identities.written"
_IDENTITY_KEY = "concat_ws('|', mmsi, imo, source, md5(name))"
_FIRST_STAND_IN_MMSI = 990_000_000  # From here on they are our own numbers, not real MMSIs


def _has_extra_zeros(imo: str) -> str:
    # is_valid_imo on the day of this migration
    number = f"({imo} / 100)"
    total = " + ".join(f"{number} / {10 ** (6 - i)} % 10 * {7 - i}" for i in range(6))
    return f"""(COALESCE({imo}, 0) BETWEEN 100000000 AND 999999999 AND {imo} % 100 = 0
        AND ({number} BETWEEN 1000000 AND 1999999 OR {number} BETWEEN 5000000 AND 9999999)
        AND {number} NOT IN (1234567, 5555555) AND ({total}) % 10 = {number} % 10)"""


def _belongs_to_another_size(mmsi: str, length: str, imo: str) -> str:
    # The size rule of app.services.hull_identity. A record without a length can be the same ship
    return f"""EXISTS (
        SELECT 1 FROM vessels other
        WHERE other.mmsi <> {mmsi} AND other.length > 0 AND {length} > 0
          AND abs(other.length - {length}) > GREATEST(15.0, 0.1 * GREATEST(other.length, {length}))
          AND (other.imo IN ({imo}, {imo} / 100) OR other.mmsi IN (
              SELECT known.mmsi FROM vessel_identities known WHERE known.imo IN ({imo}, {imo} / 100))))"""


def upgrade() -> None:
    # Ingestion of the old version still writes. Ships are locked in the order that other writers use, their keys
    # stay free for new positions (NO KEY), and a clash is tried again.
    op.execute(f"""
        DO $$
        BEGIN
            FOR attempt IN 1..10 LOOP
                BEGIN
                    PERFORM set_config('lock_timeout', '5s', true);

                    CREATE TEMP TABLE imo_ships ON COMMIT DROP AS
                    SELECT v.mmsi, v.imo, COALESCE(left(trim(v.name), 255), '') AS name,
                           LEAST(COALESCE(v.created_at, v.last_seen), v.last_seen) AS first_seen, v.last_seen
                    FROM vessels v
                    WHERE {_has_extra_zeros("v.imo")} AND NOT {_belongs_to_another_size("v.mmsi", "v.length", "v.imo")}
                    ORDER BY v.mmsi FOR NO KEY UPDATE OF v;

                    CREATE TEMP TABLE imo_replaced ON COMMIT DROP AS
                    SELECT i.mmsi, i.imo, i.name, i.source, i.first_seen, i.last_seen
                    FROM vessel_identities i LEFT JOIN vessels v ON v.mmsi = i.mmsi
                    WHERE {_has_extra_zeros("i.imo")}
                      AND NOT {_belongs_to_another_size("i.mmsi", "v.length", "i.imo")};

                    -- A ship heard for the first time after vessel_identities was filled has no row with its number
                    CREATE TEMP TABLE imo_written ON COMMIT DROP AS
                    SELECT mmsi, imo / 100 AS imo, name, source, min(first_seen) AS first_seen, max(last_seen) AS last_seen
                    FROM (
                        SELECT mmsi, imo, name, source, first_seen, last_seen FROM imo_replaced
                        UNION ALL
                        SELECT mmsi, imo, name, 'ais', first_seen, last_seen FROM imo_ships
                        WHERE last_seen IS NOT NULL AND mmsi < {_FIRST_STAND_IN_MMSI}
                    ) sent GROUP BY 1, 2, 3, 4;
                    UPDATE imo_written w SET first_seen = LEAST(w.first_seen, i.first_seen),
                                             last_seen = GREATEST(w.last_seen, i.last_seen)
                    FROM vessel_identities i
                    WHERE (i.mmsi, i.imo, i.name, i.source) = (w.mmsi, w.imo, w.name, w.source);

                    INSERT INTO data_repair_undo
                    SELECT '{_SHIPS}', mmsi::text, jsonb_build_object('imo', imo) FROM imo_ships
                    UNION ALL
                    SELECT '{_REPLACED}', {_IDENTITY_KEY}, to_jsonb(r) FROM imo_replaced r
                    UNION ALL
                    SELECT '{_WRITTEN}', {_IDENTITY_KEY}, to_jsonb(w) || jsonb_build_object('before', (
                        SELECT to_jsonb(i) FROM vessel_identities i
                        WHERE (i.mmsi, i.imo, i.name, i.source) = (w.mmsi, w.imo, w.name, w.source)))
                    FROM imo_written w;

                    UPDATE vessels v SET imo = s.imo / 100 FROM imo_ships s WHERE s.mmsi = v.mmsi;
                    DELETE FROM vessel_identities i USING imo_replaced r
                    WHERE (i.mmsi, i.imo, i.name, i.source) = (r.mmsi, r.imo, r.name, r.source);
                    INSERT INTO vessel_identities (mmsi, imo, name, source, first_seen, last_seen)
                    SELECT mmsi, imo, name, source, first_seen, last_seen FROM imo_written
                    ON CONFLICT (mmsi, imo, name, source)
                    DO UPDATE SET first_seen = EXCLUDED.first_seen, last_seen = EXCLUDED.last_seen;

                    PERFORM set_config('lock_timeout', '0', true);
                    RETURN;
                EXCEPTION WHEN deadlock_detected OR lock_not_available THEN
                    RAISE NOTICE 'Repair of IMO numbers, attempt %: %', attempt, SQLERRM;
                    PERFORM pg_sleep(1);
                END;
            END LOOP;
            RAISE EXCEPTION 'IMO numbers could not be repaired: the vessels table stayed locked';
        END $$
    """)
    if not op.get_context().as_sql:
        _log_result()


def _log_result() -> None:
    repaired = f"SELECT count(*) FROM data_repair_undo WHERE table_name = '{_SHIPS}'"
    left = f"SELECT mmsi, name, imo FROM vessels WHERE {_has_extra_zeros('imo')} ORDER BY mmsi"
    connection = op.get_bind()
    logger.info("IMO numbers with two extra zeros: %s ships repaired", connection.execute(sa.text(repaired)).scalar())
    for mmsi, name, imo in connection.execute(sa.text(left)):
        logger.warning("Not repaired, IMO %s belongs to a ship of another size: %s (MMSI %s)", imo // 100, name, mmsi)


def downgrade() -> None:
    """Puts every old value back, except where a ship sent something new since."""
    # The duplicate cleanup empties the number of the older record of a ship, once both have the right one
    op.execute(f"""
        UPDATE vessels v SET imo = (u.old_values->>'imo')::bigint FROM data_repair_undo u
        WHERE u.table_name = '{_SHIPS}' AND u.row_key = v.mmsi::text
          AND (v.imo IS NULL OR v.imo = (u.old_values->>'imo')::bigint / 100)
    """)
    row = "jsonb_populate_record(NULL::vessel_identities, {})"
    op.execute(f"""
        DELETE FROM vessel_identities i USING data_repair_undo u, {row.format("u.old_values")} w
        WHERE u.table_name = '{_WRITTEN}' AND i = w
    """)
    op.execute(f"""
        INSERT INTO vessel_identities SELECT old.* FROM data_repair_undo u, {row.format("u.old_values->'before'")} old
        WHERE u.table_name = '{_WRITTEN}' AND u.old_values->'before' <> 'null' ON CONFLICT DO NOTHING
    """)
    op.execute(f"""
        INSERT INTO vessel_identities SELECT old.* FROM data_repair_undo u, {row.format("u.old_values")} old
        WHERE u.table_name = '{_REPLACED}' ON CONFLICT DO NOTHING
    """)
    op.execute(f"DELETE FROM data_repair_undo WHERE table_name IN ('{_SHIPS}', '{_REPLACED}', '{_WRITTEN}')")
