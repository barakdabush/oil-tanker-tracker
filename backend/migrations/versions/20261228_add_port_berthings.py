"""Add port_berthings: one row per tanker port call with its finished anchorage wait.

Revision ID: add_port_berthings
Revises: add_ais_gap_silence_reason
Create Date: 2026-12-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_port_berthings"
down_revision: Union[str, None] = "add_ais_gap_silence_reason"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "port_berthings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("mmsi", sa.BigInteger(), sa.ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False),
        sa.Column("port_id", sa.Integer(), sa.ForeignKey("ports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("arrival_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("berth_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("wait_hours", sa.Float(), nullable=False),
        sa.Column("arrival_known", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="history"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.UniqueConstraint("mmsi", "port_id", "berth_start", name="uq_port_berthings_berth"),
    )
    op.create_index("idx_port_berthings_port_berth", "port_berthings", ["port_id", "berth_start"])


def downgrade() -> None:
    op.drop_index("idx_port_berthings_port_berth", table_name="port_berthings")
    op.drop_table("port_berthings")
