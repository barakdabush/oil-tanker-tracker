"""The ship-to-ship meetings that are going on now.

The detector keeps an open meeting in its own memory and stores it in ``sts_events`` only when it is over, so
``sts_events`` never holds one that is still going on. After each run it writes the open ones here, for the
counts. A meeting is written once it lasted long enough and passes the same two checks as a stored one: two
ships in a port area must swing at anchor, and the tracks must agree with the place.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import STSOpenMeeting, Vessel, VesselPosition
from app.services.ship_records import is_latest_record
from app.utils.port_zones import commercial_tanker_filter
from app.utils.sts_geometry import heading_swing_deg
from app.utils.sts_spoofing import verify_sts_event_tracks

logger = logging.getLogger(__name__)

DETECTOR_INTERVAL = timedelta(minutes=10)
_CHECKED_TRACK = timedelta(hours=24)  # Enough to see a ship swing, and little to read for a meeting of weeks

Pair = tuple[int, int]


def longest_silence() -> timedelta:
    """The detector holds a meeting open for the grace time after it last saw the two ships together, and looks
    again one interval later. What it did not confirm for longer is not going on, or the detector stands still."""
    return timedelta(minutes=settings.STS_ENCOUNTER_GRACE_MIN) + DETECTOR_INTERVAL


async def count_ongoing_meetings(db: AsyncSession, now: datetime) -> int:
    """Each pair of ships counts once. The old record of a ship that changed its MMSI does not count."""
    shown = select(Vessel.mmsi).where(commercial_tanker_filter(Vessel), is_latest_record(Vessel))
    query = select(func.count()).select_from(STSOpenMeeting).where(
        STSOpenMeeting.last_together_at >= now - longest_silence(),
        STSOpenMeeting.vessel_a_mmsi.in_(shown),
        STSOpenMeeting.vessel_b_mmsi.in_(shown),
    )
    return (await db.execute(query)).scalar() or 0


def is_real_meeting(encounter: Mapping, positions_a: list, positions_b: list, now: datetime) -> bool:
    if encounter["rule"] == "anchorage":
        swings = [heading_swing_deg(p.heading for p in positions) for positions in (positions_a, positions_b)]
        if not any(swing is not None and swing > settings.STS_MIN_SWING_DEG for swing in swings):
            return False  # Can be two jetties next to each other
    place = SimpleNamespace(
        lat=encounter["lat"], lon=encounter["lon"], end_time=now,
        start_time=max(encounter["start_time"], now - _CHECKED_TRACK),
    )
    return verify_sts_event_tracks(place, positions_a, positions_b)[0]


async def _checked(session: AsyncSession, waiting: Mapping[Pair, Mapping], now: datetime) -> list[Pair]:
    if not waiting:
        return []
    since = max(min(e["start_time"] for e in waiting.values()), now - _CHECKED_TRACK)
    since -= timedelta(hours=settings.STS_TRACK_VERIFY_CONTEXT_HOURS)
    p = VesselPosition
    rows = await session.execute(
        select(p.mmsi, p.time, p.latitude, p.longitude, p.speed, p.heading)
        .where(p.mmsi.in_({mmsi for pair in waiting for mmsi in pair}), p.time >= since, p.time <= now)
        .order_by(p.time)
    )
    tracks: dict[int, list] = defaultdict(list)
    for row in rows:
        tracks[row.mmsi].append(row)

    def during(mmsi: int, encounter: Mapping) -> list:
        """The headings from before the meeting say nothing about it, the places do."""
        return [
            row if row.time >= encounter["start_time"] else SimpleNamespace(**{**row._mapping, "heading": None})
            for row in tracks[mmsi]
        ]

    return [
        pair for pair, encounter in waiting.items()
        if is_real_meeting(encounter, during(pair[0], encounter), during(pair[1], encounter), now)
    ]


async def store_open_meetings(
    session: AsyncSession, together: Mapping[Pair, Mapping], ended: Collection[Pair], now: datetime
) -> None:
    """``together``: the open encounters whose ships were seen together in this run. ``ended``: those that are over.

    A pair that is known already was checked before, and keeps its start after a restart of the detector.
    """
    table = STSOpenMeeting
    pair_columns = tuple_(table.vessel_a_mmsi, table.vessel_b_mmsi)
    over = table.last_together_at < now - longest_silence()
    if ended:
        over = or_(over, pair_columns.in_(list(ended)))
    await session.execute(delete(table).where(over))

    known = {tuple(row) for row in await session.execute(select(table.vessel_a_mmsi, table.vessel_b_mmsi))}
    seen_again = list(known & together.keys())
    if seen_again:
        await session.execute(update(table).where(pair_columns.in_(seen_again)).values(last_together_at=now))

    long_enough = timedelta(minutes=settings.STS_MIN_DURATION_MIN)
    waiting = {
        pair: encounter for pair, encounter in together.items()
        if pair not in known and now - encounter["start_time"] >= long_enough
    }
    new = await _checked(session, waiting, now)
    if new:
        await session.execute(
            pg_insert(table).on_conflict_do_nothing(),
            [
                {
                    "vessel_a_mmsi": pair[0], "vessel_b_mmsi": pair[1],
                    "started_at": waiting[pair]["start_time"], "last_together_at": now,
                }
                for pair in new
            ],
        )


async def record_open_meetings(
    open_session: Callable, encounters: Mapping[frozenset, Mapping], together: set, before: set, now: datetime
) -> None:
    """In its own transaction, so that a fault here never costs a stored event."""

    def ordered(key: frozenset) -> Pair:
        return min(key), max(key)

    try:
        async with open_session() as session:
            await store_open_meetings(
                session,
                {ordered(key): encounters[key] for key in together & encounters.keys()},
                {ordered(key) for key in before - encounters.keys()},
                now,
            )
            await session.commit()
    except Exception as e:
        logger.error(f"Ongoing STS meetings not updated, so their count is old: {type(e).__name__}: {e}")
