"""Snapshots of the global oil-on-water estimate.

Revision ID: add_oil_on_water_snapshots
Revises: add_ais_coverage
Create Date: 2026-12-25
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_oil_on_water_snapshots"
down_revision: Union[str, None] = "add_ais_coverage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oil_on_water_snapshots",
        sa.Column("time", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("total_bbl", sa.Float(), nullable=False),
        sa.Column("low_bbl", sa.Float(), nullable=False),
        sa.Column("high_bbl", sa.Float(), nullable=False),
        sa.Column("ships_counted", sa.Integer(), nullable=False),
        sa.Column("ships_live", sa.Integer(), nullable=False),
        sa.Column("ships_carried", sa.Integer(), nullable=False),
        sa.Column("ships_expired", sa.Integer(), nullable=False),
        sa.Column("untracked_extrapolated_bbl", sa.Float(), nullable=False, server_default="0"),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("oil_on_water_snapshots")
