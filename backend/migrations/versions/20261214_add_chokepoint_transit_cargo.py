"""Add cargo_status and estimated_barrels snapshot columns to chokepoint_transits.

Revision ID: add_chokepoint_transit_cargo
Revises: reset_intraday_deep_snaps
Create Date: 2026-12-14
"""

from alembic import op
import sqlalchemy as sa

revision = "add_chokepoint_transit_cargo"
down_revision = "reset_intraday_deep_snaps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chokepoint_transits", sa.Column("cargo_status", sa.String(length=20), nullable=True))
    op.add_column("chokepoint_transits", sa.Column("estimated_barrels", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("chokepoint_transits", "estimated_barrels")
    op.drop_column("chokepoint_transits", "cargo_status")
