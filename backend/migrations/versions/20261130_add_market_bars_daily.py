"""Add market_bars_daily table (full OHLCV history for the deep forecaster).

Revision ID: add_market_bars_daily
Revises: add_ml_model_artifacts
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "add_market_bars_daily"
down_revision = "add_ml_model_artifacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "market_bars_daily",
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("bar_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Float()),
        sa.Column("high", sa.Float()),
        sa.Column("low", sa.Float()),
        sa.Column("close", sa.Float(), nullable=False),
        sa.Column("volume", sa.Float()),
        sa.Column("fetched_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("symbol", "bar_date"),
    )


def downgrade() -> None:
    op.drop_table("market_bars_daily")
