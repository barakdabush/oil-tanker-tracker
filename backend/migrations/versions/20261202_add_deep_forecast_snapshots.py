"""Add deep_forecast_snapshots table for live scorecard tracking.

Revision ID: add_deep_forecast_snapshots
Revises: add_market_bars_daily
Create Date: 2026-12-02
"""

from alembic import op
import sqlalchemy as sa


revision = "add_deep_forecast_snapshots"
down_revision = "add_market_bars_daily"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deep_forecast_snapshots",
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("horizon", sa.String(8), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(64), nullable=False, server_default="HAR-TFT + HAR-TCN Ensemble"),
        sa.Column("data_cutoff", sa.String(16), nullable=True),
        sa.Column("spot_price_usd", sa.Float(), nullable=False),
        sa.Column("predicted_price_usd", sa.Float(), nullable=False),
        sa.Column("predicted_return_pct", sa.Float(), nullable=False),
        sa.Column("band70_low_usd", sa.Float(), nullable=False),
        sa.Column("band70_high_usd", sa.Float(), nullable=False),
        sa.Column("band90_low_usd", sa.Float(), nullable=False),
        sa.Column("band90_high_usd", sa.Float(), nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("conviction", sa.String(16), nullable=False),
        sa.Column("prob_up_pct", sa.Float(), nullable=True),
        sa.Column("prob_down_pct", sa.Float(), nullable=True),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("actual_price_usd", sa.Float(), nullable=True),
        sa.Column("actual_return_pct", sa.Float(), nullable=True),
        sa.Column("hit_direction", sa.Boolean(), nullable=True),
        sa.Column("in_band70", sa.Boolean(), nullable=True),
        sa.Column("in_band90", sa.Boolean(), nullable=True),
        sa.Column("abs_err_pct", sa.Float(), nullable=True),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("symbol", "as_of_date", "horizon"),
    )
    op.create_index("ix_deep_forecast_snapshots_sym_date", "deep_forecast_snapshots", ["symbol", "as_of_date"])


def downgrade() -> None:
    op.drop_index("ix_deep_forecast_snapshots_sym_date", table_name="deep_forecast_snapshots")
    op.drop_table("deep_forecast_snapshots")
