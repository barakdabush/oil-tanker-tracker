"""Add data_coverage_daily (which dates we were blind) and port_daily_stats.data_source.

Revision ID: add_data_coverage_daily
Revises: add_chokepoint_transit_cargo
Create Date: 2026-12-16 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_data_coverage_daily"
down_revision: Union[str, None] = "add_chokepoint_transit_cargo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_coverage_daily",
        sa.Column("stat_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),  # ok | partial | blind
        sa.Column("reason", sa.String(length=48), nullable=True),
        sa.Column("positions_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("distinct_vessels", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active_hours", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("baseline_vessels", sa.Integer(), nullable=True),
        sa.Column("vessel_ratio", sa.Float(), nullable=True),
        sa.Column("port_stats_ports", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("port_stats_source", sa.String(length=16), nullable=True),  # live | backfill | none
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.PrimaryKeyConstraint("stat_date"),
    )
    op.create_index("idx_data_coverage_status", "data_coverage_daily", ["status", "stat_date"])
    op.add_column(
        "port_daily_stats",
        sa.Column("data_source", sa.String(length=16), nullable=False, server_default="live"),
    )


def downgrade() -> None:
    op.drop_column("port_daily_stats", "data_source")
    op.drop_index("idx_data_coverage_status", table_name="data_coverage_daily")
    op.drop_table("data_coverage_daily")
