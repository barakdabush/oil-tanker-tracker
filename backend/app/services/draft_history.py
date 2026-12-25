"""Give every ship its own empty and full draft, from months of reports.

Reading all of vessel_positions each time would be too heavy, so each UTC day is summed up once in
vessel_draft_days. Missing days are read one at a time, each in its own short transaction, with a pause
after each. The ranges are then worked out from that small table, for all MMSIs of a ship together.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple, Optional

from sqlalchemy import delete, func, select, text, update

from app.database import async_session
from app.models import Vessel, VesselDraftDay, VesselPosition
from app.services.draft_repair import drafts_are_repaired
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.cargo import is_draft_physically_valid, typical_full_draft
from app.utils.draft_evidence import DraftSighting, full_draft, trusted_extremes

logger = logging.getLogger(__name__)

RUN_EVERY_S = 6 * 3600
RETRY_S = 15 * 60
STARTUP_DELAY_S = 240  # After the ship register had its turn
PAUSE_BETWEEN_DAYS_S = 5.0
HISTORY_DAYS = 180  # An error that lasted long enough to be believed is forgotten after this
SHIPS_PER_READ = 200
SHIPS_PER_WRITE = 100  # The AIS writer updates the same rows all the time

_SUM_UP_DAY = text(
    """
    INSERT INTO vessel_draft_days (day, mmsi, draft, reports, first_seen, last_seen)
    SELECT CAST(:day AS date), mmsi, draft, count(*), min(time), max(time)
    FROM vessel_positions
    WHERE time >= :start AND time < :end AND draft > 0
    GROUP BY mmsi, draft
    ON CONFLICT (day, mmsi, draft) DO UPDATE
    SET reports = EXCLUDED.reports, first_seen = EXCLUDED.first_seen, last_seen = EXCLUDED.last_seen
    """
)


async def _days_to_read(today: date) -> list[date]:
    """Days without a summary, plus yesterday, today and the newest one summed up: they may have grown."""
    oldest = today - timedelta(days=HISTORY_DAYS)
    async with async_session() as session:
        first = (await session.execute(select(func.min(VesselPosition.time)))).scalar()
        done = set((await session.execute(select(VesselDraftDay.day).distinct())).scalars().all())
    if first is None:
        return []
    start = max(oldest, first.astimezone(timezone.utc).date())
    days = [start + timedelta(days=n) for n in range((today - start).days + 1)]
    may_have_grown = min(today - timedelta(days=1), max(done, default=today))
    return [day for day in days if day not in done or day >= may_have_grown]


async def _sum_up(day: date) -> None:
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    async with async_session() as session:
        await session.execute(_SUM_UP_DAY, {"day": day, "start": start, "end": start + timedelta(days=1)})
        await session.commit()


async def _load_ships() -> dict[int, list]:
    """``{MMSI heard last: every record that is surely the same ship}``."""
    columns = (
        Vessel.mmsi, Vessel.length, Vessel.beam, Vessel.own_empty_draft, Vessel.own_full_draft, Vessel.registered_draft,
        Vessel.superseded_by_mmsi, Vessel.superseded_surely,
    )
    async with async_session() as session:
        records = (await session.execute(select(*columns).order_by(Vessel.mmsi))).all()
    ships: dict[int, list] = defaultdict(list)
    for record in records:
        same_ship = record.superseded_by_mmsi is not None and record.superseded_surely
        ships[record.superseded_by_mmsi if same_ship else record.mmsi].append(record)
    return ships


class OwnDrafts(NamedTuple):
    """The columns of ``vessels`` this job writes."""

    own_empty_draft: Optional[float]
    own_full_draft: Optional[float]


def _own_drafts(records: list, reported: dict[int, list]) -> OwnDrafts:
    sightings = []
    for record in records:
        for row in reported.get(record.mmsi, ()):
            if is_draft_physically_valid(row.draft, record.length):
                sightings.append(DraftSighting(row.draft, row.first_seen, row.last_seen, row.reports))
    lightest, deepest = trusted_extremes(sightings)
    registered = next((r.registered_draft for r in records if r.registered_draft is not None), None)
    typical = next((t for r in records if (t := typical_full_draft(r.length, r.beam))), None)
    return OwnDrafts(lightest, full_draft(deepest, registered, typical))


async def _write(changes: list[tuple[int, OwnDrafts]]) -> None:
    async def write() -> None:
        async with async_session() as session:
            for mmsi, own in changes:
                await session.execute(update(Vessel).where(Vessel.mmsi == mmsi).values(**own._asdict()))
            await session.commit()

    await run_with_deadlock_retry(write, label="draft_ranges")


async def update_ranges() -> int:
    """Work out every ship's range again. Returns how many records changed."""
    ships = list((await _load_ships()).values())
    changes = []
    for start in range(0, len(ships), SHIPS_PER_READ):
        batch = ships[start : start + SHIPS_PER_READ]
        mmsis = [record.mmsi for records in batch for record in records]
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        VesselDraftDay.mmsi, VesselDraftDay.draft, VesselDraftDay.reports,
                        VesselDraftDay.first_seen, VesselDraftDay.last_seen,
                    ).where(VesselDraftDay.mmsi.in_(mmsis))
                )
            ).all()
        reported: dict[int, list] = defaultdict(list)
        for row in rows:
            reported[row.mmsi].append(row)
        for records in batch:
            own = _own_drafts(records, reported)
            changes += [(r.mmsi, own) for r in records if (r.own_empty_draft, r.own_full_draft) != own]
    changes.sort(key=lambda change: change[0])  # In the order other writers lock rows
    for start in range(0, len(changes), SHIPS_PER_WRITE):
        await _write(changes[start : start + SHIPS_PER_WRITE])
    return len(changes)


async def _is_ready() -> bool:
    """A day is summed up only once, so not before the repair of its drafts."""
    async with async_session() as session:
        return await drafts_are_repaired(session)


class DraftHistoryKeeper:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_S)
        while True:
            try:
                ready = await _is_ready()
                if ready:
                    await self.run()
                await asyncio.sleep(RUN_EVERY_S if ready else RETRY_S)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Draft ranges not updated, the last ones stay in use: {type(e).__name__}: {e}")
                await asyncio.sleep(RETRY_S)

    async def run(self) -> int:
        """Returns how many ship records changed."""
        started = time.time()
        today = datetime.now(timezone.utc).date()
        days = await _days_to_read(today)
        for day in days:
            await _sum_up(day)
            await asyncio.sleep(PAUSE_BETWEEN_DAYS_S)
        async with async_session() as session:
            await session.execute(
                delete(VesselDraftDay).where(VesselDraftDay.day < today - timedelta(days=HISTORY_DAYS))
            )
            await session.commit()
        changed = await update_ranges()
        logger.info(f"Draft ranges: read {len(days)} days, {changed} records changed, in {time.time() - started:.0f}s")
        return changed
