"""Rebuild finished port waits (`port_berthings`) for all past days, then the ML feature that uses them.

Run from ``backend/`` (DATABASE_URL set, e.g. inside the backend container):

    python -m scripts.backfill_port_berthings --dry-run           # count what the replay would write
    python -m scripts.backfill_port_berthings                     # full rebuild from 2026-03-25
    python -m scripts.backfill_port_berthings --skip-replay       # only the interval-log era + feature
    python -m scripts.backfill_port_berthings --features-only     # only recompute the ML feature

Three steps, each replacing what it covers, so the script can be re-run at any time:

1. replay: berths from ``--from`` up to the hand-over day (a week after ``vessel_state_history``
   starts) are rebuilt from stored positions (``source='replay'``);
2. history: berths from the hand-over day on are rebuilt from the interval log (``source='history'``);
3. features: ``oil_market_snapshots.avg_port_wait_hours`` (the port wait index, see
   ``port_wait_index_hours``) is recomputed for every snapshot day from ``--from`` on.
   No other feature column is touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select, update  # noqa: E402

from app.database import async_session  # noqa: E402
from app.models import OilMarketSnapshot, PortBerthing  # noqa: E402
from app.services.port_berthing_replay import replay_berthings  # noqa: E402
from app.services.port_wait_tracker import (  # noqa: E402
    PortWaitTracker,
    history_handover,
    port_wait_index_hours,
)

logger = logging.getLogger(__name__)


def _midnight(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), timezone.utc)


async def _delete_berthings(start: datetime, end: datetime | None) -> int:
    async with async_session() as session:
        stmt = delete(PortBerthing).where(PortBerthing.berth_start >= start)
        if end is not None:
            stmt = stmt.where(PortBerthing.berth_start < end)
        deleted = (await session.execute(stmt)).rowcount
        await session.commit()
    return deleted


async def _recompute_feature(start: date, dry_run: bool) -> dict:
    async with async_session() as session:
        days = (
            await session.execute(
                select(OilMarketSnapshot.snapshot_date)
                .where(OilMarketSnapshot.snapshot_date >= start)
                .order_by(OilMarketSnapshot.snapshot_date)
            )
        ).scalars().all()
        filled = 0
        for d in days:
            value = await port_wait_index_hours(session, _midnight(d + timedelta(days=1)))
            filled += value is not None
            if not dry_run:
                await session.execute(
                    update(OilMarketSnapshot)
                    .where(OilMarketSnapshot.snapshot_date == d)
                    .values(avg_port_wait_hours=value)
                )
        if not dry_run:
            await session.commit()
    return {"days": len(days), "days_with_value": filled}


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2026, 3, 25))
    p.add_argument("--dry-run", action="store_true", help="replay without writing; history and feature steps are skipped")
    p.add_argument("--skip-replay", action="store_true")
    p.add_argument("--skip-history", action="store_true")
    p.add_argument("--skip-features", action="store_true")
    p.add_argument("--features-only", action="store_true", help="skip replay and history; recompute the ML feature")
    a = p.parse_args()
    if a.features_only:
        a.skip_replay = a.skip_history = True
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    async with async_session() as session:
        handover = await history_handover(session)
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    replay_end = handover.date() if handover else tomorrow
    report: dict = {"from": a.start.isoformat(), "handover": replay_end.isoformat()}

    if not a.skip_replay and a.start < replay_end:
        if not a.dry_run:
            report["replay_deleted"] = await _delete_berthings(_midnight(a.start), _midnight(replay_end))
        report["replay"] = await replay_berthings(a.start, replay_end, dry_run=a.dry_run)

    if a.dry_run:
        print(json.dumps(report, indent=2))
        return

    if not a.skip_history and handover is not None:
        since = max(handover, _midnight(a.start))
        report["history_deleted"] = await _delete_berthings(since, None)
        report["history_written"] = await PortWaitTracker().refresh(since=since)

    if not a.skip_features:
        report["features"] = await _recompute_feature(a.start, dry_run=False)

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
