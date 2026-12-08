"""Add state_reason column to vessels for operational-state observability and anomaly detection.

Revision ID: add_vessel_state_reason
Revises: add_gnss_spoofing_events
Create Date: 2026-12-08
"""

from alembic import op
import sqlalchemy as sa

revision = "add_vessel_state_reason"
down_revision = "add_gnss_spoofing_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS state_reason VARCHAR(48)"))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE vessels DROP COLUMN IF EXISTS state_reason"))
