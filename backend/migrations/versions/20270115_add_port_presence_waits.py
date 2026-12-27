"""Store how long the ships at anchor had waited, per port and finished day.

The Ports page took it from port_daily_stats, which includes river barges. ``calculation`` is the version of the
calculation that made the row: the worker finds the days of an older one and works them out again, one by one, so
the charts keep their values until then.

Revision ID: add_port_presence_waits
Revises: add_chokepoint_passages
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_port_presence_waits"
down_revision: Union[str, None] = "add_chokepoint_passages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE port_presence_daily ADD COLUMN IF NOT EXISTS avg_wait_hours DOUBLE PRECISION")
    op.execute("ALTER TABLE port_presence_daily ADD COLUMN IF NOT EXISTS median_wait_hours DOUBLE PRECISION")
    op.execute("ALTER TABLE port_presence_daily ADD COLUMN IF NOT EXISTS calculation INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE port_presence_daily DROP COLUMN IF EXISTS calculation")
    op.execute("ALTER TABLE port_presence_daily DROP COLUMN IF EXISTS median_wait_hours")
    op.execute("ALTER TABLE port_presence_daily DROP COLUMN IF EXISTS avg_wait_hours")
