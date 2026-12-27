"""Remember which ships a register clearly calls something else than a tanker, so that they can be hidden.

Such a ship reports as a tanker by mistake, or a receiver mixed its message with that of a tanker. The daily ship
register job fills the column, the first time a few minutes after the start of the worker.

Revision ID: add_vessel_is_other_ship
Revises: add_port_presence_waits
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_vessel_is_other_ship"
down_revision: Union[str, None] = "add_port_presence_waits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS is_other_ship BOOLEAN")


def downgrade() -> None:
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS is_other_ship")
