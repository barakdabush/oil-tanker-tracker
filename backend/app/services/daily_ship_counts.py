"""How many ships were possibly dark, or floating storage, per UTC day (docs/fleet-movement.md).

The one calculation for every stored day. A ship counts for a day when it was so at any moment of it. A day on which
it could not be known is missing from the result. It is not 0.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AISGap, Vessel, VesselStateHistory
from app.services.ship_records import of_shown_ship
from app.services.state_intervals import MAX_STAY, load_state_intervals
from app.utils.dark_ships import SUSPICIOUS_REASONS, was_possibly_dark
from app.utils.port_calls import LYING_AT_SEA_STATES
from app.utils.port_clock import FLOATING_STORAGE_AFTER, SILENT_AFTER, floating_storage_times

_SHIPS_AT_ONCE = 300
_SHIP = func.coalesce(Vessel.superseded_by_mmsi, Vessel.mmsi)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, timezone.utc)


def _first_whole_day(moment: Optional[datetime]) -> Optional[date]:
    """The first day that starts at or after ``moment``."""
    if moment is None:
        return None
    day = moment.astimezone(timezone.utc).date()
    return day if _midnight(day) == moment else day + timedelta(days=1)


def _ships_per_day(
    times: Iterable[tuple[int, datetime, datetime]], first: Optional[date], last: date
) -> dict[date, int]:
    """``times``: a ship, and from when until when. Every day from ``first`` to ``last`` is known, so it can be 0."""
    if first is None:
        return {}
    ships: dict[date, set[int]] = {first + timedelta(days=n): set() for n in range((last - first).days + 1)}
    for ship, start, end in times:
        day = max(start.astimezone(timezone.utc).date(), first)
        while day <= last and _midnight(day) < end:
            ships[day].add(ship)
            day += timedelta(days=1)
    return {day: len(found) for day, found in ships.items()}


async def count_possibly_dark(session: AsyncSession, first: date, last: date, now: datetime) -> dict[date, int]:
    """Unknown before the detector stored why a ship was silent: a gap that ended earlier has no reason."""
    reasons_since = select(func.min(AISGap.gap_end)).where(
        AISGap.status == "resolved", AISGap.silence_reason.in_(SUSPICIOUS_REASONS)
    )
    known_from = _first_whole_day((await session.execute(reasons_since)).scalar())
    if known_from is None:
        return {}
    first = max(first, known_from)
    query = (
        select(_SHIP, AISGap.gap_start + SILENT_AFTER, func.coalesce(AISGap.gap_end, now))
        .join(Vessel, Vessel.mmsi == AISGap.mmsi)
        .where(
            was_possibly_dark(AISGap),
            AISGap.gap_start + SILENT_AFTER < _midnight(last + timedelta(days=1)),
            or_(AISGap.gap_end.is_(None), AISGap.gap_end >= _midnight(first)),
            of_shown_ship(AISGap.mmsi),
        )
    )
    rows = (await session.execute(query)).all()
    return _ships_per_day(((ship, start, end) for ship, start, end in rows if start < end), first, last)


async def count_floating_storage(session: AsyncSession, first: date, last: date) -> dict[date, int]:
    """Unknown in the first week in which ships had states."""
    states_since = (await session.execute(select(func.min(VesselStateHistory.started_at)))).scalar()
    if states_since is None:
        return {}
    first = max(first, _first_whole_day(states_since + FLOATING_STORAGE_AFTER))
    query = (
        select(Vessel.mmsi, _SHIP, Vessel.last_seen)
        .join(VesselStateHistory, VesselStateHistory.mmsi == Vessel.mmsi)
        .where(
            VesselStateHistory.state.in_(LYING_AT_SEA_STATES),
            VesselStateHistory.cargo_status == "laden",
            VesselStateHistory.started_at < _midnight(last + timedelta(days=1)),
            or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at >= _midnight(first)),
            Vessel.last_seen.isnot(None),
            of_shown_ship(VesselStateHistory.mmsi),
        )
        .distinct()
    )
    ships = (await session.execute(query)).all()
    times = []
    for start in range(0, len(ships), _SHIPS_AT_ONCE):
        chunk = ships[start : start + _SHIPS_AT_ONCE]
        periods = await load_state_intervals(session, [ship.mmsi for ship in chunk], _midnight(first) - MAX_STAY)
        for mmsi, ship, last_seen in chunk:
            of_ship = sorted(periods[mmsi], key=lambda period: period.started_at)
            times += [(ship, *when) for when in floating_storage_times(of_ship, last_seen + SILENT_AFTER)]
    return _ships_per_day(times, first, last)
