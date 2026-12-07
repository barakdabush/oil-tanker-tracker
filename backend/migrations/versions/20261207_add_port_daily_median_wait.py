"""Add median_wait_hours to port_daily_stats for outlier-resistant historical wait trends.

Revision ID: add_port_daily_median_wait
Revises: add_missing_major_tanker_ports
Create Date: 2026-12-07
"""

from typing import Sequence, Union
from alembic import op


revision: str = "add_port_daily_median_wait"
down_revision: Union[str, None] = "add_missing_major_tanker_ports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE port_daily_stats "
        "ADD COLUMN IF NOT EXISTS median_wait_hours DOUBLE PRECISION"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE port_daily_stats DROP COLUMN IF EXISTS median_wait_hours")
