"""Barrels moved per day estimates.

Revision ID: add_oil_flow_estimates
Revises: add_oil_on_water_snapshots
Create Date: 2026-12-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_oil_flow_estimates"
down_revision: Union[str, None] = "add_oil_on_water_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oil_flow_estimates",
        sa.Column("time", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("flow_bbl_d", sa.Float(), nullable=True),
        sa.Column("flow_low_bbl_d", sa.Float(), nullable=True),
        sa.Column("flow_high_bbl_d", sa.Float(), nullable=True),
        sa.Column("turnover_per_day", sa.Float(), nullable=True),
        sa.Column("well_observed_ships", sa.Integer(), nullable=False),
        sa.Column("observed_loads_bbl_d", sa.Float(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("oil_flow_estimates")
