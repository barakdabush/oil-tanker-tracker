"""Store how an STS encounter was detected and whether oil likely moved.

Revision ID: add_sts_assessment
Revises: add_port_inbound_daily
Create Date: 2026-12-31
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_sts_assessment"
down_revision: Union[str, None] = "add_port_inbound_daily"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sts_events", sa.Column("detection_rule", sa.String(16), nullable=True))
    op.add_column("sts_events", sa.Column("cargo_transfer", sa.String(16), nullable=True))
    op.add_column("sts_events", sa.Column("cargo_from_mmsi", sa.BigInteger(), nullable=True))
    op.add_column("sts_events", sa.Column("sanctioned_vessel", sa.Boolean(), nullable=True))


def downgrade() -> None:
    for col in ("sanctioned_vessel", "cargo_from_mmsi", "cargo_transfer", "detection_rule"):
        op.drop_column("sts_events", col)
