"""Remember where each deadweight came from, and which ships carry gas.

Revision ID: add_vessel_registry_fields
Revises: reassess_sts_events
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_registry_fields"
down_revision: Union[str, None] = "reassess_sts_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dwt_source VARCHAR(16)")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS is_gas_carrier BOOLEAN")


def downgrade() -> None:
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS is_gas_carrier")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS dwt_source")
