"""Add port_calls: every tanker port call the cargo detector sees.

Revision ID: add_port_calls
Revises: add_portwatch_port_daily
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "add_port_calls"
down_revision: Union[str, None] = "add_portwatch_port_daily"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "port_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("mmsi", sa.BigInteger(), sa.ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False),
        sa.Column("port_id", sa.Integer(), sa.ForeignKey("ports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("arrival_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("berth_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("departure_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("draft_in", sa.Float(), nullable=True),
        sa.Column("draft_out", sa.Float(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column(
            "cargo_event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cargo_events.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.UniqueConstraint("mmsi", "port_id", "arrival_time", name="uq_port_calls_visit"),
    )
    op.create_index("idx_port_calls_port_departure", "port_calls", ["port_id", "departure_time"])


def downgrade() -> None:
    op.drop_index("idx_port_calls_port_departure", table_name="port_calls")
    op.drop_table("port_calls")
