"""Add the official weekly US crude exports, to check our own numbers against.

Revision ID: add_eia_crude_exports
Revises: add_fleet_movement_daily
"""

from alembic import op

revision = "add_eia_crude_exports"
down_revision = "add_fleet_movement_daily"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE oil_fundamentals_weekly ADD COLUMN IF NOT EXISTS eia_crude_exports_kbd DOUBLE PRECISION")


def downgrade() -> None:
    op.execute("ALTER TABLE oil_fundamentals_weekly DROP COLUMN IF EXISTS eia_crude_exports_kbd")
