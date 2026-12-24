"""Keep the call sign of each sanctioned ship, to confirm matches by MMSI.

Filled by the next download of the list, which runs when the worker starts.

Revision ID: add_ofac_callsign
Revises: add_vessel_registry_fields
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_ofac_callsign"
down_revision: Union[str, None] = "add_vessel_registry_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE ofac_sanctioned_vessels ADD COLUMN IF NOT EXISTS callsign VARCHAR(20)")


def downgrade() -> None:
    op.execute("ALTER TABLE ofac_sanctioned_vessels DROP COLUMN IF EXISTS callsign")
