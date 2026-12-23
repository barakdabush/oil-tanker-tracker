"""AIS coverage grid and the out_of_coverage gap status.

A silent tanker is only "dark" when we would have expected to hear it; silences outside
our measured AIS coverage become ``out_of_coverage``.

Revision ID: add_ais_coverage
Revises: add_oil_terminal_zone_polygons
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_ais_coverage"
down_revision: Union[str, None] = "add_oil_terminal_zone_polygons"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ADD VALUE must commit before the value is used; run it outside the migration transaction.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE ais_gap_status ADD VALUE IF NOT EXISTS 'out_of_coverage'")
    op.create_table(
        "ais_coverage_cells",
        sa.Column("cell_lat", sa.Integer(), primary_key=True),
        sa.Column("cell_lon", sa.Integer(), primary_key=True),
        sa.Column("active_hours", sa.Integer(), nullable=False),
        sa.Column("window_hours", sa.Integer(), nullable=False),
        sa.Column("vessels", sa.Integer(), nullable=False),
        sa.Column("covered", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ais_coverage_cells")
    # Postgres cannot drop an enum value; fold any out_of_coverage gaps back into "dark".
    op.execute("UPDATE ais_gaps SET status = 'dark' WHERE status = 'out_of_coverage'")
