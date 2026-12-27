"""Work out the ships per port and day again: they still included the largest river barges.

Those barges were taken for sea-going ships because of our own estimate of their weight. Each row now also stores the rule
for barges that it was made with, so the worker finds the days of another rule and does them again. That also covers rows that
the old worker still writes while this runs.

Deletes all rows of port_presence_daily. The worker fills them again from the stored history. The old rows are not kept.

Revision ID: rework_port_presence
Revises: repair_imo_extra_zeros
Create Date: 2026-12-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "rework_port_presence"
down_revision: Union[str, None] = "repair_imo_extra_zeros"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE port_presence_daily ADD COLUMN IF NOT EXISTS shown_ships_rule INTEGER")
    op.execute("DELETE FROM port_presence_daily")


def downgrade() -> None:
    op.execute("DELETE FROM port_presence_daily")
    op.execute("ALTER TABLE port_presence_daily DROP COLUMN IF EXISTS shown_ships_rule")
