"""Add eta_updated_at column to vessels for tracking AIS ETA freshness.

Revision ID: add_eta_updated_at
Revises: add_vessel_schedules
Create Date: 2026-11-29
"""

from alembic import op

revision = "add_eta_updated_at"
down_revision = "add_vessel_schedules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS eta_updated_at TIMESTAMPTZ")


def downgrade() -> None:
    op.drop_column("vessels", "eta_updated_at")
