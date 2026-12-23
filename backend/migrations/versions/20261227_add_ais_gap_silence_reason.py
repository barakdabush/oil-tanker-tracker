"""Store why a silent tanker is dark or out of coverage, and the motion used to judge it.

Revision ID: add_ais_gap_silence_reason
Revises: add_oil_flow_estimates
Create Date: 2026-12-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_ais_gap_silence_reason"
down_revision: Union[str, None] = "add_oil_flow_estimates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ais_gaps", sa.Column("silence_reason", sa.String(40), nullable=True))
    op.add_column("ais_gaps", sa.Column("motion_source", sa.String(16), nullable=True))
    op.add_column("ais_gaps", sa.Column("motion_speed_kn", sa.Float(), nullable=True))
    op.add_column("ais_gaps", sa.Column("motion_course", sa.Float(), nullable=True))


def downgrade() -> None:
    for col in ("motion_course", "motion_speed_kn", "motion_source", "silence_reason"):
        op.drop_column("ais_gaps", col)
