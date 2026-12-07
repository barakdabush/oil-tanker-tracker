"""Add gnss_spoofing_events table for regional GNSS spoofing / EW monitoring.

Revision ID: add_gnss_spoofing_events
Revises: add_missing_major_tanker_ports
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "add_gnss_spoofing_events"
down_revision = "add_missing_major_tanker_ports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gnss_spoofing_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("region_name", sa.String(length=128), nullable=False),
        sa.Column("center_lat", sa.Float(), nullable=False),
        sa.Column("center_lon", sa.Float(), nullable=False),
        sa.Column("radius_km", sa.Float(), nullable=False, server_default=sa.text("1.5")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'active'")),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default=sa.text("'moderate'")),
        sa.Column("peak_vessel_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_vessel_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("impacted_dwt", sa.Float(), nullable=False, server_default=sa.text("0")),
        sa.Column("affected_mmsis", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("sample_vessels", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )
    op.create_index("ix_gnss_spoofing_events_started_at", "gnss_spoofing_events", ["started_at"])
    op.create_index("ix_gnss_spoofing_events_last_seen_at", "gnss_spoofing_events", ["last_seen_at"])
    op.create_index("ix_gnss_spoofing_events_status", "gnss_spoofing_events", ["status"])
    op.create_index("idx_gnss_spoofing_status_started", "gnss_spoofing_events", ["status", "started_at"])


def downgrade() -> None:
    op.drop_index("idx_gnss_spoofing_status_started", table_name="gnss_spoofing_events")
    op.drop_index("ix_gnss_spoofing_events_status", table_name="gnss_spoofing_events")
    op.drop_index("ix_gnss_spoofing_events_last_seen_at", table_name="gnss_spoofing_events")
    op.drop_index("ix_gnss_spoofing_events_started_at", table_name="gnss_spoofing_events")
    op.drop_table("gnss_spoofing_events")
