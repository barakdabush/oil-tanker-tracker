"""Store which tankers passed which chokepoint, and how many tankers we heard near it.

`PassageMonitor` follows new positions every few minutes. It keeps the last position of each ship in memory,
so a round only reads what came in since the last one. The past is counted by `passage_history.py`.
Both only add rows: a passage that is stored already is skipped.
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
from app.models import ChokepointPassage, Vessel
from app.services.chokepoint_monitor import _resolve_transit_cargo
from app.services.passage_lines import build_passage_line
from app.services.passage_tracker import PassageTracker
from app.types.chokepoints import Passage, PassageLine, ShipPosition
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

_SCAN_EVERY_S = 5 * 60
_LATE_ROWS = timedelta(minutes=15)  # Positions are stored some minutes after their own time
_LONGEST_FIRST_SCAN = timedelta(hours=72)  # So that a stop of the worker leaves no hole
_OLDEST_LAST_POSITION = timedelta(days=30)
_SAME_PASSAGE = timedelta(hours=1)
_PASSAGES_PER_STATEMENT = 1000  # PostgreSQL takes at most 32,767 values in one statement, and a passage has 8
_HEARING_EVERY = timedelta(hours=1)
_NEAR_LINE_DEGREES = 0.5  # About 55 km


async def load_lines(session: AsyncSession) -> list[PassageLine]:
    rows = await session.execute(
        text("SELECT id, name, ST_AsText(passage_line) AS line FROM chokepoints WHERE passage_line IS NOT NULL")
    )
    return [build_passage_line(r.id, r.name, _points(r.line)) for r in rows]


def _points(wkt: str) -> tuple[tuple[float, float], ...]:
    pairs = wkt[wkt.index("(") + 1 : wkt.index(")")].split(",")
    return tuple((float(lon), float(lat)) for lon, lat in (pair.split() for pair in pairs))


async def limit_time(session: AsyncSession) -> None:
    """Until the next commit. Better no number for a while than a slow site."""
    await session.execute(text("SET LOCAL statement_timeout = '2min'"))


def tankers():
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
    parts = (found[start : start + _PASSAGES_PER_STATEMENT] for start in range(0, len(found), _PASSAGES_PER_STATEMENT))
    return sum([await _store_part(session, part) for part in parts])


async def _store_part(session: AsyncSession, found: list[tuple[int, Passage]]) -> int:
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
        self._first_read: Optional[datetime] = None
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
            await limit_time(session)
            if self._tracker is None:
                self._lines = await load_lines(session)
                self._tracker = PassageTracker(self._lines)
                self._read_until = await self._start_of_first_scan(session, now)
                self._first_read = self._read_until
            since = self._read_until - _LATE_ROWS
            heard = select(Vessel.mmsi).where(Vessel.last_seen > since, *tankers())
            mmsis = list((await session.execute(heard)).scalars())
            added = 0
            for start in range(0, len(mmsis), 500):
                added += await self._follow_ships(session, mmsis[start : start + 500], since)
            await session.commit()
            self._read_until = now
            self._tracker.forget_silent_since(now - _OLDEST_LAST_POSITION)
            if self._hearing_at is None or now - self._hearing_at >= _HEARING_EVERY:
                await limit_time(session)
                for day in self._days_to_sum_up(now):
                    await store_hearing(session, self._lines, day)
                await session.commit()
                self._hearing_at = now
        logger.info(f"Chokepoints: {added} new passages, {len(mmsis)} tankers heard since {since:%H:%M} UTC")
        return added

    def _days_to_sum_up(self, now: datetime) -> list[date]:
        """Yesterday and today. In the first round also the days since the last stop, but only full ones."""
        yesterday = now.date() - timedelta(days=1)
        first = yesterday
        if self._hearing_at is None and self._first_read:
            first = min(yesterday, self._first_read.date() + timedelta(days=1))
        return [first + timedelta(days=n) for n in range((now.date() - first).days + 1)]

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
