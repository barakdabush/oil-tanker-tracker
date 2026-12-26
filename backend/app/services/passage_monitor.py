"""Store which tankers passed which chokepoint, and how many tankers we heard near it.

`PassageMonitor` follows new positions every few minutes. It keeps the last position of each ship in memory,
so a round only reads what came in since the last one. `PassageHistory` does the same once for the past
70 days, a few ships at a time. Both only add rows: a passage that is stored already is skipped.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import ChokepointHearingDaily, ChokepointPassage, DataRepair, Vessel
from app.services.chokepoint_monitor import _resolve_transit_cargo
from app.services.data_checks.runner import busy_reason
from app.services.draft_repair import drafts_are_repaired
from app.services.passage_lines import build_passage_line
from app.services.passage_tracker import PassageTracker
from app.types.chokepoints import Passage, PassageLine, ShipPosition
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

HISTORY_DAYS = 70  # Back to October, where the older strait counts start
_HISTORY_NAME = "chokepoint_passages"
_FINISHED = "finished"
_SCAN_EVERY_S = 5 * 60
_LATE_ROWS = timedelta(minutes=15)  # Positions are stored some minutes after their own time
_LONGEST_FIRST_SCAN = timedelta(hours=24)
_OLDEST_LAST_POSITION = timedelta(days=30)
_SAME_PASSAGE = timedelta(hours=1)
_HEARING_EVERY = timedelta(hours=1)
_NEAR_LINE_DEGREES = 0.5  # About 55 km
_SHIPS_PER_STEP = 50
_PAUSE_S = 1.0
_BUSY_WAIT_S = 60
_RETRY_S = 30 * 60


async def load_lines(session: AsyncSession) -> list[PassageLine]:
    rows = await session.execute(
        text("SELECT id, name, ST_AsText(passage_line) AS line FROM chokepoints WHERE passage_line IS NOT NULL")
    )
    return [build_passage_line(r.id, r.name, _points(r.line)) for r in rows]


def _points(wkt: str) -> tuple[tuple[float, float], ...]:
    pairs = wkt[wkt.index("(") + 1 : wkt.index(")")].split(",")
    return tuple((float(lon), float(lat)) for lon, lat in (pair.split() for pair in pairs))


async def _limit_time(session: AsyncSession) -> None:
    """Until the next commit. Better no number for a while than a slow site."""
    await session.execute(text("SET LOCAL statement_timeout = '2min'"))


def _tankers():
    return Vessel.ship_type.in_(settings.AIS_TANKER_TYPES), commercial_tanker_filter(Vessel)


async def _positions(
    session: AsyncSession, mmsis: list[int], since: datetime
) -> dict[int, list[ShipPosition]]:
    rows = await session.execute(
        text("""
            SELECT mmsi, time, latitude, longitude, draft FROM vessel_positions
            WHERE mmsi = ANY(:mmsis) AND time > :since AND latitude IS NOT NULL AND longitude IS NOT NULL
            ORDER BY mmsi, time
        """),
        {"mmsis": mmsis, "since": since},
    )
    tracks: dict[int, list[ShipPosition]] = defaultdict(list)
    for r in rows:
        tracks[r.mmsi].append(ShipPosition(r.time, r.latitude, r.longitude, r.draft))
    return tracks


async def _last_positions_before(
    session: AsyncSession, mmsis: list[int], before: datetime
) -> dict[int, ShipPosition]:
    rows = await session.execute(
        text("""
            SELECT ship.mmsi, last.time, last.latitude, last.longitude, last.draft
            FROM unnest(CAST(:mmsis AS bigint[])) AS ship(mmsi)
            CROSS JOIN LATERAL (
                SELECT time, latitude, longitude, draft FROM vessel_positions p
                WHERE p.mmsi = ship.mmsi AND p.time > :oldest AND p.time <= :before
                  AND latitude IS NOT NULL AND longitude IS NOT NULL
                ORDER BY time DESC LIMIT 1
            ) last
        """),
        {"mmsis": mmsis, "before": before, "oldest": before - _OLDEST_LAST_POSITION},
    )
    return {r.mmsi: ShipPosition(r.time, r.latitude, r.longitude, r.draft) for r in rows}


def _follow(tracker: PassageTracker, tracks: dict[int, list[ShipPosition]]) -> list[tuple[int, Passage]]:
    return [
        (mmsi, passage) for mmsi, track in tracks.items() for position in track for passage in tracker.add(mmsi, position)
    ]


async def store_passages(session: AsyncSession, found: list[tuple[int, Passage]]) -> int:
    """Add the passages that are not stored yet, with what the ship carried. Returns how many were new."""
    if not found:
        return 0
    mmsis = sorted({mmsi for mmsi, _ in found})
    ships = {v.mmsi: v for v in (await session.execute(select(Vessel).where(Vessel.mmsi.in_(mmsis)))).scalars()}
    stored: dict[tuple[int, int, bool], list[datetime]] = defaultdict(list)
    columns = (ChokepointPassage.chokepoint_id, ChokepointPassage.mmsi, ChokepointPassage.inward, ChokepointPassage.passed_at)
    first = min(passage.passed_at for _, passage in found) - _SAME_PASSAGE
    known = select(*columns).where(ChokepointPassage.mmsi.in_(mmsis), ChokepointPassage.passed_at >= first)
    for chokepoint_id, mmsi, inward, passed_at in await session.execute(known):
        stored[chokepoint_id, mmsi, inward].append(passed_at)

    rows = []
    for mmsi, passage in found:
        times = stored[passage.chokepoint_id, mmsi, passage.inward]
        if mmsi not in ships or any(abs(passage.passed_at - t) < _SAME_PASSAGE for t in times):
            continue
        times.append(passage.passed_at)
        cargo_status, barrels = _resolve_transit_cargo(draft_on_entry=passage.draft, vessel=ships[mmsi])
        rows.append(
            {**passage._asdict(), "mmsi": mmsi, "cargo_status": cargo_status, "estimated_barrels": barrels}
        )
    if rows:
        await session.execute(insert(ChokepointPassage).values(rows).on_conflict_do_nothing())
    return len(rows)


async def store_hearing(session: AsyncSession, lines: Iterable[PassageLine], day: date) -> None:
    """Count the tankers heard within about 55 km of each line on one day (UTC)."""
    start = datetime.combine(day, datetime.min.time(), timezone.utc)
    ids, west, south, east, north = [], [], [], [], []
    for line in lines:
        lons, lats = zip(*line.points)
        ids.append(line.chokepoint_id)
        west.append(min(lons) - _NEAR_LINE_DEGREES)
        south.append(min(lats) - _NEAR_LINE_DEGREES)
        east.append(max(lons) + _NEAR_LINE_DEGREES)
        north.append(max(lats) + _NEAR_LINE_DEGREES)
    await session.execute(
        text("""
            INSERT INTO chokepoint_hearing_daily (chokepoint_id, day, tankers_heard)
            SELECT near.id, :day, COUNT(DISTINCT p.mmsi)
            FROM unnest(CAST(:ids AS int[]), CAST(:west AS float8[]), CAST(:south AS float8[]),
                        CAST(:east AS float8[]), CAST(:north AS float8[])) AS near(id, west, south, east, north)
            LEFT JOIN vessel_positions p
                ON p.time >= :start AND p.time < :end
               AND p.longitude BETWEEN near.west AND near.east AND p.latitude BETWEEN near.south AND near.north
            GROUP BY near.id
            ON CONFLICT (chokepoint_id, day) DO UPDATE SET tankers_heard = EXCLUDED.tankers_heard
        """),
        {
            "day": day, "start": start, "end": start + timedelta(days=1),
            "ids": ids, "west": west, "south": south, "east": east, "north": north,
        },
    )


class PassageMonitor:
    """Follows the ships that are heard now."""

    def __init__(self) -> None:
        self._lines: list[PassageLine] = []
        self._tracker: Optional[PassageTracker] = None
        self._read_until: Optional[datetime] = None
        self._hearing_at: Optional[datetime] = None

    async def run_periodic(self) -> None:
        while True:
            try:
                await self.scan()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Counting ships at chokepoints failed: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_SCAN_EVERY_S)

    async def scan(self, now: Optional[datetime] = None) -> int:
        now = now or datetime.now(timezone.utc)
        async with async_session() as session:
            await _limit_time(session)
            if self._tracker is None:
                self._lines = await load_lines(session)
                self._tracker = PassageTracker(self._lines)
                self._read_until = await self._start_of_first_scan(session, now)
            since = self._read_until - _LATE_ROWS
            heard = select(Vessel.mmsi).where(Vessel.last_seen > since, *_tankers())
            mmsis = list((await session.execute(heard)).scalars())
            added = 0
            for start in range(0, len(mmsis), 500):
                added += await self._follow_ships(session, mmsis[start : start + 500], since)
            await session.commit()
            self._read_until = now
            self._tracker.forget_silent_since(now - _OLDEST_LAST_POSITION)
            if self._hearing_at is None or now - self._hearing_at >= _HEARING_EVERY:
                await _limit_time(session)
                for day in (now.date() - timedelta(days=1), now.date()):
                    await store_hearing(session, self._lines, day)
                await session.commit()
                self._hearing_at = now
        logger.info(f"Chokepoints: {added} new passages, {len(mmsis)} tankers heard since {since:%H:%M} UTC")
        return added

    async def _follow_ships(self, session: AsyncSession, mmsis: list[int], since: datetime) -> int:
        new_ships = [mmsi for mmsi in mmsis if not self._tracker.knows(mmsi)]
        for mmsi, position in (await _last_positions_before(session, new_ships, since)).items():
            self._tracker.add(mmsi, position)
        tracks = await _positions(session, mmsis, since)
        return await store_passages(session, _follow(self._tracker, tracks))

    async def _start_of_first_scan(self, session: AsyncSession, now: datetime) -> datetime:
        """From the last stored passage, so that a restart leaves no hole."""
        last = await session.scalar(
            select(ChokepointPassage.passed_at).order_by(ChokepointPassage.passed_at.desc()).limit(1)
        )
        if last is None:
            return now - _LONGEST_FIRST_SCAN
        return max(min(last, now) - timedelta(hours=3), now - _LONGEST_FIRST_SCAN)


class PassageHistory:
    """Count the past once, so that there is a normal level to compare with."""

    async def run_once(self) -> None:
        while True:
            try:
                if await self._add_history():
                    return
            except Exception as e:
                logger.warning(f"Past chokepoint passages stopped, will be tried again: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_RETRY_S)

    async def _add_history(self) -> bool:
        since = datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)
        async with async_session() as session:
            done = await self._finished_parts(session)
            if _FINISHED in done:
                return True
            if not await self._cargo_can_be_known(session):
                return False
            lines = await load_lines(session)
            ships = select(Vessel.mmsi).where(Vessel.last_seen > since, *_tankers()).order_by(Vessel.mmsi)
            mmsis = list((await session.execute(ships)).scalars())
        last_done = max((int(part) for part in done if part.isdigit()), default=0)
        mmsis = [mmsi for mmsi in mmsis if mmsi > last_done]
        for start in range(0, len(mmsis), _SHIPS_PER_STEP):
            await self._add_ships(lines, mmsis[start : start + _SHIPS_PER_STEP], since)
        for age in range(HISTORY_DAYS, 1, -1):
            await self._wait_for_a_quiet_server()
            async with async_session() as session:
                await _limit_time(session)
                await store_hearing(session, lines, datetime.now(timezone.utc).date() - timedelta(days=age))
                await session.commit()
        async with async_session() as session:
            session.add(DataRepair(name=_HISTORY_NAME, part=_FINISHED, rows_changed=0))
            await session.commit()
        logger.info(f"Past chokepoint passages are complete: {HISTORY_DAYS} days")
        return True

    async def _add_ships(self, lines: list[PassageLine], mmsis: list[int], since: datetime) -> None:
        await self._wait_for_a_quiet_server()
        async with async_session() as session:
            await _limit_time(session)
            tracks = await _positions(session, mmsis, since)
            found = await asyncio.to_thread(_follow, PassageTracker(lines), tracks)
            added = await store_passages(session, found)
            session.add(DataRepair(name=_HISTORY_NAME, part=str(mmsis[-1]), rows_changed=added))
            await session.commit()

    @staticmethod
    async def _cargo_can_be_known(session: AsyncSession) -> bool:
        """The past is counted once, so not before the drafts are repaired and ships have their own draft range."""
        has_ranges = select(Vessel.mmsi).where(Vessel.own_full_draft.isnot(None)).limit(1)
        return await drafts_are_repaired(session) and await session.scalar(has_ranges) is not None

    @staticmethod
    async def _finished_parts(session: AsyncSession) -> set[str]:
        return set((await session.execute(select(DataRepair.part).where(DataRepair.name == _HISTORY_NAME))).scalars())

    @staticmethod
    async def _wait_for_a_quiet_server() -> None:
        await asyncio.sleep(_PAUSE_S)
        while reason := busy_reason():
            logger.info(f"Past chokepoint passages wait: {reason}")
            await asyncio.sleep(_BUSY_WAIT_S)
