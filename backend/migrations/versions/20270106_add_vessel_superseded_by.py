"""Mark the old records of a ship that went on under another MMSI, so that each ship counts once.

Filled by the worker (app/services/ship_records.py).

Revision ID: add_vessel_superseded_by
Revises: add_ofac_callsign
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_superseded_by"
down_revision: Union[str, None] = "add_ofac_callsign"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS superseded_by_mmsi BIGINT")
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS superseded_surely BOOLEAN")


def downgrade() -> None:
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS superseded_surely")
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS superseded_by_mmsi")
