"""Reset intraday-corrupted deep_forecast_snapshots so tracker re-seeds from settled daily closes.

Previously DeepForecastTracker snapshotted today's incomplete Yahoo Finance intraday bar and
froze it with ON CONFLICT DO NOTHING (e.g. Brent Dec 11 frozen at $88.42 instead of settled
$83.04), distorting predicted returns, signs, and realized scorecard errors. Clearing the table
lets DeepForecastTracker immediately re-seed strictly post-cutoff dates from settled closes.

Revision ID: reset_intraday_deep_snaps
Revises: fix_date_only_news_align
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "reset_intraday_deep_snaps"
down_revision = "fix_date_only_news_align"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM deep_forecast_snapshots"))


def downgrade() -> None:
    pass
