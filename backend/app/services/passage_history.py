"""Count the chokepoint passages of the past once, the newest days first.

It goes back in steps of 10 days. Each step reads the positions in the order of time, a few thousand at a
time, and only those of ships that can have passed a line. The passages, the ships heard near each line and
the mark that the step is done are stored in one transaction, so after a restart it goes on where it stopped.

A day before the last finished step is not counted yet. `counted_since` says so, and no number, average or
alert may use such a day.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import DataRepair, Vessel
from app.services.data_checks.runner import busy_reason
from app.services.draft_repair import drafts_are_repaired
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS
from app.services.passage_monitor import limit_time, load_lines, store_hearing, store_passages
from app.services.passage_tracker import PassageTracker
from app.types.chokepoints import Passage, PassageLine, ShipPosition
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE

logger = logging.getLogger(__name__)

HISTORY_DAYS = 180  # The oil flow chart goes back that far
_NAME = "chokepoint_passages"
_FINISHED = "finished"
_DAYS_PER_STEP = 10
_MAX_SILENCE = timedelta(hours=DAY_KNOWN_MAX_SILENCE_HOURS)
# A ship that crosses a line within 24 hours of silence was heard at most this far from it on one side
_NEAR_DEGREES = 3.0
_ROWS_AT_A_TIME = 5000
_STARTUP_DELAY_S = 60
_PAUSE_S = 5.0
_BUSY_WAIT_S = 60
_RETRY_S = 15 * 60
_FAILURES_UNTIL_ERROR = 3

# Ships heard near a line, or both inside and outside a sea whose only way in is a line
_SHIPS_THAT_CAN_HAVE_PASSED = text(f"""
    SELECT mmsi FROM (
        SELECT DISTINCT p.mmsi FROM vessel_positions p
        JOIN unnest(CAST(:west AS float8[]), CAST(:south AS float8[]), CAST(:east AS float8[]), CAST(:north AS float8[]))
             AS near(west, south, east, north)
          ON p.longitude BETWEEN near.west AND near.east AND p.latitude BETWEEN near.south AND near.north
        WHERE p.time >= :start AND p.time < :end
        UNION
        SELECT p.mmsi FROM vessel_positions p
        CROSS JOIN unnest(CAST(:sea_west AS float8[]), CAST(:sea_south AS float8[]), CAST(:sea_east AS float8[]),
                          CAST(:sea_north AS float8[])) AS sea(west, south, east, north)
        WHERE p.time >= :start AND p.time < :end
        GROUP BY p.mmsi, sea.west, sea.south
        HAVING bool_or(p.longitude BETWEEN sea.west AND sea.east AND p.latitude BETWEEN sea.south AND sea.north)
           AND NOT bool_and(p.longitude BETWEEN sea.west AND sea.east AND p.latitude BETWEEN sea.south AND sea.north)
    ) ships
    JOIN vessels v USING (mmsi)
    WHERE v.ship_type = ANY(:tanker_types) AND {COMMERCIAL_TANKER_SQL_PREDICATE}
""")
_POSITIONS_IN_ORDER = text("""
    SELECT mmsi, time, latitude, longitude, draft FROM vessel_positions
    WHERE time >= :start AND time < :end AND mmsi = ANY(:mmsis)
    ORDER BY time
""")


async def counted_since(session: AsyncSession) -> Optional[date]:
    """The first day from which on every passage is counted; None before the first step is done."""
    parts = await session.execute(select(DataRepair.part).where(DataRepair.name == _NAME, DataRepair.part != _FINISHED))
    return min((date.fromisoformat(part) for part in parts.scalars()), default=None)


def _boxes(lines: Sequence[PassageLine]) -> dict[str, list[float]]:
    boxes: dict[str, list[float]] = {}
    for line in lines:
        lons, lats = zip(*line.points)
        box = (min(lons), min(lats), max(lons), max(lats))
        for side, limit, margin in zip(("west", "south", "east", "north"), box, (-1, -1, 1, 1)):
            boxes.setdefault(side, []).append(limit + margin * _NEAR_DEGREES)
        if line.sea:
            for side, limit in zip(("sea_west", "sea_south", "sea_east", "sea_north"), line.sea.bounds):
                boxes.setdefault(side, []).append(limit)
    return {"sea_west": [], "sea_south": [], "sea_east": [], "sea_north": [], **boxes}


def _follow(tracker: PassageTracker, rows: Sequence[Any]) -> list[tuple[int, Passage]]:
    return [
        (r.mmsi, passage)
        for r in rows
        if r.latitude is not None and r.longitude is not None
        for passage in tracker.add(r.mmsi, ShipPosition(r.time, r.latitude, r.longitude, r.draft))
    ]


async def _find_passages(
    session: AsyncSession, lines: Sequence[PassageLine], start: datetime, end: datetime
) -> list[tuple[int, Passage]]:
    """Those between ``start`` and ``end``, from positions of up to 72 hours before and after."""
    window = {"start": start - _MAX_SILENCE, "end": end + _MAX_SILENCE}
    ships = await session.execute(
        _SHIPS_THAT_CAN_HAVE_PASSED, {**window, **_boxes(lines), "tanker_types": list(settings.AIS_TANKER_TYPES)}
    )
    mmsis = list(ships.scalars())
    tracker, found = PassageTracker(lines), []
    positions = await session.stream(
        _POSITIONS_IN_ORDER,
        {**window, "mmsis": mmsis},
        execution_options={"stream_results": True, "max_row_buffer": _ROWS_AT_A_TIME},
    )
    async for rows in positions.partitions(_ROWS_AT_A_TIME):
        found += await asyncio.to_thread(_follow, tracker, rows)
    return [
        (mmsi, passage)
        for mmsi, passage in found
        if start <= passage.passed_at < end and passage.silence_hours <= DAY_KNOWN_MAX_SILENCE_HOURS
    ]


async def _count_step(start: date, end: date) -> int:
    """Count the days from ``start`` up to, not including, ``end``."""
    async with async_session() as session:
        await limit_time(session)
        lines = await load_lines(session)
        midnight = datetime.min.time()
        found = await _find_passages(
            session,
            lines,
            datetime.combine(start, midnight, timezone.utc),
            datetime.combine(end, midnight, timezone.utc),
        )
        added = await store_passages(session, found)
        for age in range((end - start).days):
            await store_hearing(session, lines, start + timedelta(days=age))
        session.add(DataRepair(name=_NAME, part=start.isoformat(), rows_changed=added))
        await session.commit()
    return added


async def _wait_for_a_quiet_server() -> None:
    await asyncio.sleep(_PAUSE_S)
    while reason := busy_reason():
        logger.info(f"Past chokepoint passages wait: {reason}")
        await asyncio.sleep(_BUSY_WAIT_S)


class PassageHistory:
    async def run_once(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        failures = 0
        while True:
            try:
                if await self.count():
                    return
                failures = 0
            except Exception as e:
                failures += 1
                level = logging.ERROR if failures >= _FAILURES_UNTIL_ERROR else logging.WARNING
                logger.log(
                    level,
                    f"Past chokepoint passages stopped, failure {failures} in a row, will be tried again: "
                    f"{type(e).__name__}: {str(e)[:300]}",
                )
            await asyncio.sleep(_RETRY_S)

    async def count(self) -> bool:
        """Go on where the last run stopped. False when it has to wait for other data first."""
        today = datetime.now(timezone.utc).date()
        async with async_session() as session:
            if await session.get(DataRepair, (_NAME, _FINISHED)):
                return True
            if not await self._cargo_can_be_known(session):
                return False
            end = await counted_since(session) or today + timedelta(days=1)
        oldest = today - timedelta(days=HISTORY_DAYS)
        while end > oldest:
            await _wait_for_a_quiet_server()
            start, started = max(end - timedelta(days=_DAYS_PER_STEP), oldest), time.time()
            added = await _count_step(start, end)
            logger.info(f"Chokepoint passages counted back to {start}: {added} new, in {time.time() - started:.0f}s")
            end = start
        async with async_session() as session:
            session.add(DataRepair(name=_NAME, part=_FINISHED, rows_changed=0))
            await session.commit()
        return True

    @staticmethod
    async def _cargo_can_be_known(session: AsyncSession) -> bool:
        """The past is counted once, so not before the drafts are repaired and ships have their own draft range."""
        has_ranges = select(Vessel.mmsi).where(Vessel.own_full_draft.isnot(None)).limit(1)
        return await drafts_are_repaired(session) and await session.scalar(has_ranges) is not None
