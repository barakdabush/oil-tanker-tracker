"""Add spike_forecasts: logged next-session big-move probabilities and their outcomes.

Revision ID: add_spike_forecasts
Revises: add_port_berthings
Create Date: 2026-12-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_spike_forecasts"
down_revision: Union[str, None] = "add_port_berthings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "spike_forecasts",
        sa.Column("as_of_date", sa.Date(), primary_key=True),
        sa.Column("model", sa.String(length=16), primary_key=True),
        sa.Column("source", sa.String(length=8), primary_key=True),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("threshold_pct", sa.Float(), nullable=False),
        sa.Column("probability", sa.Float(), nullable=False),
        sa.Column("spot_close", sa.Float(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("realized_move_pct", sa.Float(), nullable=True),
        sa.Column("outcome", sa.Boolean(), nullable=True),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("spike_forecasts")
