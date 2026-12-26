"""Repair the drafts of ship records that were divided by 10 until 2026-12-03, before ingestion loads them.

Ingestion puts a ship's last known draft into its new positions. A record that still held a divided draft
therefore kept producing wrong positions. This runs before ingestion starts. The positions themselves, and
what was worked out from them, follow in the background (app/services/draft_repair.py).

- A ship not heard since the fix: its drafts are certainly divided, so they are multiplied by 10.
- A ship heard since, with a draft that is impossible for its size: unknown, until it reports again.

Old values are kept in data_repair_undo.

Revision ID: repair_vessel_drafts
Revises: add_data_check_runs
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "repair_vessel_drafts"
down_revision: Union[str, None] = "add_data_check_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FIXED = "TIMESTAMPTZ '2026-12-03 08:00+00'"


def _valid(draft: str) -> str:
    # The limits of app.utils.cargo on the day of this migration
    return f"""(CASE
        WHEN COALESCE(length, 0) <= 0 THEN {draft} BETWEEN 1.0 AND 25.3
        WHEN length >= 300 THEN {draft} BETWEEN 7.5 AND 23.5 WHEN length >= 260 THEN {draft} BETWEEN 6.0 AND 19.5
        WHEN length >= 230 THEN {draft} BETWEEN 5.0 AND 17.5 WHEN length >= 170 THEN {draft} BETWEEN 4.0 AND 16.0
        WHEN length >= 120 THEN {draft} BETWEEN 2.5 AND 13.5 ELSE {draft} BETWEEN 1.0 AND 10.0 END)"""


def _repaired(column: str) -> str:
    metres = f"round(({column} * 10)::numeric, 1)::float8"
    # Without a length a divided draft of 10 to 25 m looks like a real one of 1 to 2.5 m
    doubtful = f"(COALESCE(length, 0) <= 0 AND {column} <= 2.55)"
    return f"""CASE
        WHEN {column} IS NULL THEN NULL
        WHEN last_seen < {_FIXED} AND {column} <= 2.55 THEN CASE WHEN {_valid(metres)} THEN {metres} END
        WHEN {_valid(column)} AND NOT {doubtful} THEN {column}
    END"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS data_repairs (
            name VARCHAR(32) NOT NULL,
            part VARCHAR(64) NOT NULL,
            rows_changed INTEGER NOT NULL,
            done_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (name, part)
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS data_repair_undo (
            table_name VARCHAR(32) NOT NULL,
            row_key VARCHAR(80) NOT NULL,
            old_values JSONB NOT NULL,
            PRIMARY KEY (table_name, row_key)
        )
    """)
    # Ingestion of the old version still writes. Its new positions only need the key of a ship, which NO KEY
    # leaves free. Ships are locked in the order that other writers use, and a clash is tried again.
    op.execute(f"""
        DO $$
        BEGIN
            FOR attempt IN 1..10 LOOP
                BEGIN
                    PERFORM set_config('lock_timeout', '5s', true);
                    WITH ship AS (
                        SELECT mmsi, draft, min_draft, max_draft, {_repaired("draft")} AS new_draft,
                               {_repaired("min_draft")} AS new_min, {_repaired("max_draft")} AS new_max
                        FROM vessels
                        WHERE (draft, min_draft, max_draft) IS DISTINCT FROM
                              ({_repaired("draft")}, {_repaired("min_draft")}, {_repaired("max_draft")})
                        ORDER BY mmsi FOR NO KEY UPDATE
                    ), saved AS (
                        INSERT INTO data_repair_undo
                        SELECT 'vessels', mmsi::text,
                               jsonb_build_object('draft', draft, 'min_draft', min_draft, 'max_draft', max_draft)
                        FROM ship ON CONFLICT DO NOTHING
                    )
                    UPDATE vessels v SET draft = s.new_draft, min_draft = s.new_min, max_draft = s.new_max
                    FROM ship s WHERE s.mmsi = v.mmsi;
                    PERFORM set_config('lock_timeout', '0', true);
                    RETURN;
                EXCEPTION WHEN deadlock_detected OR lock_not_available THEN
                    RAISE NOTICE 'Repair of ship drafts, attempt %: %', attempt, SQLERRM;
                    PERFORM pg_sleep(1);
                END;
            END LOOP;
            RAISE EXCEPTION 'Ship drafts could not be repaired: the vessels table stayed locked';
        END $$
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE vessels v SET draft = (u.old_values->>'draft')::float8,
            min_draft = (u.old_values->>'min_draft')::float8, max_draft = (u.old_values->>'max_draft')::float8
        FROM data_repair_undo u WHERE u.table_name = 'vessels' AND u.row_key = v.mmsi::text
    """)
    op.execute("DROP TABLE IF EXISTS data_repair_undo")
    op.execute("DROP TABLE IF EXISTS data_repairs")
