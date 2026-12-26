"""Keep a small daily record of reported drafts, and the maximum draught from the ship register.

The worker fills the new table in small steps, and then each ship's own empty and full draft from it.

Revision ID: add_vessel_draft_history
Revises: repair_vessel_drafts
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_draft_history"
down_revision: Union[str, None] = "repair_vessel_drafts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS registered_draft DOUBLE PRECISION")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS own_empty_draft DOUBLE PRECISION")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS own_full_draft DOUBLE PRECISION")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS vessel_draft_days (
            day DATE NOT NULL,
            mmsi BIGINT NOT NULL,
            draft DOUBLE PRECISION NOT NULL,
            reports INTEGER NOT NULL,
            first_seen TIMESTAMPTZ NOT NULL,
            last_seen TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (day, mmsi, draft)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_vessel_draft_days_mmsi ON vessel_draft_days (mmsi)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS vessel_draft_days")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS own_full_draft")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS own_empty_draft")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS registered_draft")
