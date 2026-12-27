"""Keep since when a ship lies in a port, also through a silence, and whether that is known.

New columns and a new table only: no stored value is changed. ``port_stays`` starts as a copy of ``port_berthings`` and
``port_calls``, so the screens keep their numbers until the worker has done the ships again.

Revision ID: add_stay_known
Revises: add_port_presence_waits
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_stay_known"
down_revision: Union[str, None] = "add_port_presence_waits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COPY = """
    INSERT INTO port_stays (
        mmsi, port_id, berth_start, arrival_time, arrival_known, wait_hours, wait_known, departure_time, departure_known
    )
    SELECT b.mmsi, b.port_id, b.berth_start, b.arrival_time, b.arrival_known, b.wait_hours, b.arrival_known,
           max(c.departure_time), count(c.departure_time) > 0
    FROM port_berthings b
    LEFT JOIN port_calls c ON c.mmsi = b.mmsi AND c.port_id = b.port_id AND c.berth_start = b.berth_start
    GROUP BY b.id
    ON CONFLICT DO NOTHING
"""


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS lying_since TIMESTAMPTZ")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS lying_since_known BOOLEAN")
    op.execute("ALTER TABLE vessel_state_history ADD COLUMN IF NOT EXISTS lying_port_id INTEGER")
    op.execute("ALTER TABLE vessel_state_history ADD COLUMN IF NOT EXISTS lying_state VARCHAR(32)")
    op.execute("ALTER TABLE vessel_state_history ADD COLUMN IF NOT EXISTS lying_since TIMESTAMPTZ")
    op.execute("ALTER TABLE vessel_state_history ADD COLUMN IF NOT EXISTS lying_since_known BOOLEAN")
    op.execute("""
        CREATE TABLE IF NOT EXISTS port_stays (
            mmsi BIGINT NOT NULL REFERENCES vessels (mmsi) ON DELETE CASCADE,
            port_id INTEGER NOT NULL REFERENCES ports (id) ON DELETE CASCADE,
            berth_start TIMESTAMPTZ NOT NULL,
            arrival_time TIMESTAMPTZ NOT NULL,
            arrival_known BOOLEAN NOT NULL,
            wait_hours DOUBLE PRECISION NOT NULL,
            wait_known BOOLEAN NOT NULL,
            departure_time TIMESTAMPTZ,
            departure_known BOOLEAN NOT NULL,
            PRIMARY KEY (mmsi, port_id, berth_start)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_port_stays_port_berth ON port_stays (port_id, berth_start)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_port_stays_port_departure ON port_stays (port_id, departure_time)")
    op.execute(_COPY)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS port_stays")
    for column in ("lying_since_known", "lying_since", "lying_state", "lying_port_id"):
        op.execute(f"ALTER TABLE vessel_state_history DROP COLUMN IF EXISTS {column}")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS lying_since_known")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS lying_since")
    # So that the worker does the ships again after the next upgrade
    op.execute("DELETE FROM data_repairs WHERE name = 'port_stays'")
