"""Keep a small daily record of reported drafts, and the maximum draught from the ship register.

The worker fills the new table in small steps. deepest_draft starts from the old max_draft, because the rule that
tells LNG carriers from oil tankers needs a value from the first minute.

Revision ID: add_vessel_draft_history
Revises: add_data_check_runs
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_draft_history"
down_revision: Union[str, None] = "add_data_check_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS registered_draft DOUBLE PRECISION")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS deepest_draft DOUBLE PRECISION")
    op.execute("UPDATE vessels SET deepest_draft = max_draft WHERE deepest_draft IS NULL AND max_draft IS NOT NULL")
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
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS deepest_draft")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS registered_draft")
