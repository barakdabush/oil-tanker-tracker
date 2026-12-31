"""Remember which tankers are alongside each other now, to count the transfers that are going on.

Revision ID: add_sts_open_meetings
Revises: add_eia_crude_exports
"""

from alembic import op

revision = "add_sts_open_meetings"
down_revision = "add_eia_crude_exports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sts_open_meetings (
            vessel_a_mmsi BIGINT NOT NULL REFERENCES vessels (mmsi) ON DELETE CASCADE,
            vessel_b_mmsi BIGINT NOT NULL REFERENCES vessels (mmsi) ON DELETE CASCADE,
            started_at TIMESTAMPTZ NOT NULL,
            last_together_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (vessel_a_mmsi, vessel_b_mmsi)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sts_open_meetings")
