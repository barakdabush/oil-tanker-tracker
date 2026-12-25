"""Join repeat meetings of the same two ships, and note when a draft change is shared by meetings.

No row is deleted or rewritten here; the worker fills the columns.

Revision ID: add_sts_meeting_id
Revises: add_vessel_tanker_type
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_sts_meeting_id"
down_revision: Union[str, None] = "add_vessel_tanker_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sts_events ADD COLUMN IF NOT EXISTS meeting_id UUID REFERENCES sts_events(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE sts_events ADD COLUMN IF NOT EXISTS draft_basis VARCHAR(8)")
    op.execute("ALTER TABLE sts_events ADD COLUMN IF NOT EXISTS draft_shared_mmsi BIGINT")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sts_events_meeting_id ON sts_events (meeting_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sts_events_meeting_id")
    op.execute("ALTER TABLE sts_events DROP COLUMN IF EXISTS draft_shared_mmsi")
    op.execute("ALTER TABLE sts_events DROP COLUMN IF EXISTS draft_basis")
    op.execute("ALTER TABLE sts_events DROP COLUMN IF EXISTS meeting_id")
