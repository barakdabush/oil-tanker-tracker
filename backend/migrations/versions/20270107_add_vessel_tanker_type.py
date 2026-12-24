"""Remember what each tanker carries, how we know it, and where its bow points.

Filled by the worker: the types by the daily ship register job, the direction by position reports.

Revision ID: add_vessel_tanker_type
Revises: add_vessel_superseded_by
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_tanker_type"
down_revision: Union[str, None] = "add_vessel_superseded_by"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS tanker_type VARCHAR(8)")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS tanker_type_source VARCHAR(12)")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS last_heading DOUBLE PRECISION")


def downgrade() -> None:
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS last_heading")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS tanker_type_source")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS tanker_type")
