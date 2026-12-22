"""Add port_inbound_daily: how many ships were heading to each port, per UTC day.

Revision ID: add_port_inbound_daily
Revises: add_spike_forecasts
Create Date: 2026-12-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_port_inbound_daily"
down_revision: Union[str, None] = "add_spike_forecasts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists() -> bool:
    return sa.inspect(op.get_bind()).has_table("port_inbound_daily")


def upgrade() -> None:
    if _table_exists():
        return
    op.create_table(
        "port_inbound_daily",
        sa.Column("port_id", sa.Integer(), sa.ForeignKey("ports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("stat_date", sa.Date(), primary_key=True),
        sa.Column("inbound_count", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )


def downgrade() -> None:
    if _table_exists():
        op.drop_table("port_inbound_daily")
