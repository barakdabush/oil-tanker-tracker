"""Keep every name, MMSI and IMO a ship has reported.

``vessels`` holds only the latest values, and the duplicate cleanup empties the IMO of the
older record, which breaks the link between a ship's old and new MMSI. Filled at first with
what ``vessels`` still knows; links erased before this migration come back only when the old
MMSI reports again.

Revision ID: add_vessel_identities
Revises: reassess_sts_events
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "add_vessel_identities"
down_revision: Union[str, None] = "reassess_sts_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "vessel_identities",
        sa.Column("mmsi", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("imo", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("name", sa.String(255), primary_key=True),
        sa.Column("source", sa.String(8), primary_key=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_vessel_identities_imo", "vessel_identities", ["imo"])
    # 990M+ are our own stand-in numbers, not real MMSIs
    op.execute(
        "INSERT INTO vessel_identities (mmsi, imo, name, source, first_seen, last_seen) "
        "SELECT mmsi, COALESCE(imo, 0), COALESCE(TRIM(name), ''), 'ais', "
        "LEAST(COALESCE(created_at, last_seen), last_seen), last_seen "
        "FROM vessels WHERE last_seen IS NOT NULL AND mmsi < 990000000 "
        "AND (imo IS NOT NULL OR TRIM(name) <> '')"
    )


def downgrade() -> None:
    op.drop_index("ix_vessel_identities_imo", table_name="vessel_identities")
    op.drop_table("vessel_identities")
