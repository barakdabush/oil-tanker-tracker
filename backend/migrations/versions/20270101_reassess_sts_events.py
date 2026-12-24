"""Let the STS scan judge ended events again.

Stored verdicts used only the recorded part of a meeting, and skipped drafts from before
2026-12-03 because they were stored ten times too small. Emptying the verdict makes
``backfill_draft_evidence`` recompute it, a few events per scan. The draft changes, status
and confidence stay.

Revision ID: reassess_sts_events
Revises: add_sts_assessment
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op


revision: str = "reassess_sts_events"
down_revision: Union[str, None] = "add_sts_assessment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE sts_events SET cargo_transfer = NULL, cargo_from_mmsi = NULL, estimated_volume_barrels = NULL "
        "WHERE end_time IS NOT NULL AND status != 'dismissed'"
    )


def downgrade() -> None:
    """Nothing to undo: the verdicts are recomputed from stored positions."""
