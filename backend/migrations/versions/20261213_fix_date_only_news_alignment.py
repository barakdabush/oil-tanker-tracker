"""Re-anchor date-only news events to the day's close and drop their invalid intraday impacts.

Google News date-sliced backfill reports only the publication *date* (local midnight, which is
07:00:00/08:00:00 UTC). Impacts for those events were measured from an arbitrary intraday time,
so 1h/4h/pre-event returns were noise. Events are re-anchored to 21:00 UTC (trading days) and the
stale impact rows are deleted so the analyzer recomputes them with daily-only horizons.

Revision ID: fix_date_only_news_align
Revises: add_port_berth_cap_uae
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "fix_date_only_news_align"
down_revision = "add_port_berth_cap_uae"
branch_labels = None
depends_on = None

_DATE_ONLY = (
    "EXTRACT(HOUR FROM first_seen_at AT TIME ZONE 'UTC') IN (7, 8) "
    "AND EXTRACT(MINUTE FROM first_seen_at AT TIME ZONE 'UTC') = 0 "
    "AND EXTRACT(SECOND FROM first_seen_at AT TIME ZONE 'UTC') = 0"
)


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""
            DELETE FROM news_event_price_impacts
            WHERE event_id IN (SELECT id FROM news_events WHERE {_DATE_ONLY})
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE news_events
            SET market_aligned_at = CASE EXTRACT(ISODOW FROM first_seen_at AT TIME ZONE 'UTC')::int
                WHEN 6 THEN (date_trunc('day', first_seen_at AT TIME ZONE 'UTC') + INTERVAL '1 day 22 hours') AT TIME ZONE 'UTC'
                WHEN 7 THEN (date_trunc('day', first_seen_at AT TIME ZONE 'UTC') + INTERVAL '1 day 21 hours') AT TIME ZONE 'UTC'
                ELSE (date_trunc('day', first_seen_at AT TIME ZONE 'UTC') + INTERVAL '21 hours') AT TIME ZONE 'UTC'
            END
            WHERE {_DATE_ONLY}
            """
        )
    )


def downgrade() -> None:
    # Irreversible data correction: original (invalid) alignments are not restorable.
    pass
