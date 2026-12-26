"""Ships per port as an average over the day, and no false zeros for ports without a destination code.

- New table port_presence_daily: average ships at berth and waiting per finished UTC day. The worker fills it.
- port_inbound_daily gets a sum and a number of runs, for the average of the ships on their way.
- Deletes stored zeros of ports that were linked to no destination code: nothing was counted there, so the
  number is unknown. The deleted rows are kept in data_repair_undo.

Revision ID: add_port_presence_daily
Revises: add_vessel_draft_history
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_port_presence_daily"
down_revision: Union[str, None] = "add_vessel_draft_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS port_presence_daily (
            port_id INTEGER NOT NULL REFERENCES ports (id) ON DELETE CASCADE,
            stat_date DATE NOT NULL,
            inside_avg DOUBLE PRECISION,
            waiting_avg DOUBLE PRECISION,
            data_source VARCHAR(8) NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (port_id, stat_date)
        )
    """)
    op.execute("ALTER TABLE port_inbound_daily ADD COLUMN IF NOT EXISTS inbound_sum INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE port_inbound_daily ADD COLUMN IF NOT EXISTS run_count INTEGER NOT NULL DEFAULT 0")
    # JPNAI (Narashino) is only a side harbour of Chiba, whose own code is not in our dataset
    op.execute("""
        WITH removed AS (
            DELETE FROM port_inbound_daily d
            WHERE d.inbound_count = 0 AND NOT EXISTS (
                SELECT 1 FROM unlocode_ports u WHERE u.oil_port_id = d.port_id AND u.locode <> 'JPNAI'
            )
            RETURNING d.port_id, d.stat_date, d.updated_at
        )
        INSERT INTO data_repair_undo (table_name, row_key, old_values)
        SELECT 'port_inbound_daily', port_id || ':' || stat_date,
               jsonb_build_object('port_id', port_id, 'stat_date', stat_date, 'updated_at', updated_at)
        FROM removed ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.execute("""
        INSERT INTO port_inbound_daily (port_id, stat_date, inbound_count, updated_at)
        SELECT (old_values->>'port_id')::int, (old_values->>'stat_date')::date, 0,
               (old_values->>'updated_at')::timestamptz
        FROM data_repair_undo u
        WHERE table_name = 'port_inbound_daily' AND EXISTS (
            SELECT 1 FROM ports p WHERE p.id = (u.old_values->>'port_id')::int
        )
        ON CONFLICT DO NOTHING
    """)
    op.execute("DELETE FROM data_repair_undo WHERE table_name = 'port_inbound_daily'")
    op.execute("ALTER TABLE port_inbound_daily DROP COLUMN IF EXISTS run_count")
    op.execute("ALTER TABLE port_inbound_daily DROP COLUMN IF EXISTS inbound_sum")
    op.execute("DROP TABLE IF EXISTS port_presence_daily")
