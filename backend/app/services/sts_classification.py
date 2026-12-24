"""Give every STS event its type, so the map, the alerts and the journey all agree."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Vessel
from app.schemas import STSEventResponse
from app.services.sts_event_filter import load_valid_sts_events
from app.types.sts import CargoAssessment, OilFlow, ShipMeetings
from app.utils.cargo import estimate_dwt_from_dimensions
from app.utils.geo import haversine_km
from app.utils.sts_flow import assess_flow

_CACHE_SECONDS = 15 * 60  # Reading every event takes about a second
_WINDOW = timedelta(days=settings.STS_ROLE_WINDOW_DAYS)


class _Met(NamedTuple):
    partner: int
    when: datetime
    place: Optional[tuple[float, float]]


class _History(NamedTuple):
    loaded_at: float
    since: datetime
    meetings: dict[int, list[_Met]]


_history: Optional[_History] = None


def _place(event) -> Optional[tuple[float, float]]:
    return None if event.lat is None or event.lon is None else (event.lat, event.lon)


def _at_spot(meetings: Sequence[_Met], spot: Optional[tuple[float, float]]) -> list[_Met]:
    if spot is None:
        return []
    return [m for m in meetings if m.place and haversine_km(*m.place, *spot) <= settings.STS_STORAGE_SPOT_KM]


async def _load_meetings(session: AsyncSession, since: datetime) -> dict[int, list[_Met]]:
    """Every meeting of every ship since then, from events that pass the usual false-alarm filters."""
    global _history
    if _history and _history.since <= since and time.monotonic() - _history.loaded_at < _CACHE_SECONDS:
        return _history.meetings
    meetings: dict[int, list[_Met]] = defaultdict(list)
    for event in await load_valid_sts_events(session, start=since):
        if event.status != "dismissed":
            meetings[event.vessel_a_mmsi].append(_Met(event.vessel_b_mmsi, event.start_time, _place(event)))
            meetings[event.vessel_b_mmsi].append(_Met(event.vessel_a_mmsi, event.start_time, _place(event)))
    _history = _History(time.monotonic(), since, dict(meetings))
    return _history.meetings


async def _load_ships(session: AsyncSession, mmsis: set[int]) -> dict[int, tuple[str, Optional[float]]]:
    """Name and size (DWT, estimated from the hull when not reported) of each ship."""
    rows = (
        await session.execute(
            select(Vessel.mmsi, Vessel.name, Vessel.dwt, Vessel.length, Vessel.beam).where(Vessel.mmsi.in_(mmsis))
        )
    ).all()
    return {
        row.mmsi: (row.name or f"MMSI {row.mmsi}", row.dwt or estimate_dwt_from_dimensions(row.length, row.beam))
        for row in rows
    }


async def classify_events(session: AsyncSession, events: Sequence, cargoes: Sequence[CargoAssessment]) -> list[OilFlow]:
    """One type per event, given what the drafts said about each."""
    if not events:
        return []
    meetings = await _load_meetings(session, min(event.start_time for event in events) - _WINDOW)
    mmsis = {mmsi for event in events for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi)}
    partners = {partner for mmsi in mmsis for partner, *_ in meetings.get(mmsi, ())}
    ships = await _load_ships(session, mmsis | partners)

    def sizes(met: Sequence[_Met]) -> tuple[Optional[float], ...]:
        return tuple(ships.get(partner, ("", None))[1] for partner in {m.partner for m in met})

    def around(mmsi: int, event) -> ShipMeetings:
        name, dwt = ships.get(mmsi, (f"MMSI {mmsi}", None))
        met = [m for m in meetings.get(mmsi, ()) if abs(m.when - event.start_time) <= _WINDOW]
        here = _at_spot(met, _place(event))
        times = [m.when for m in here]
        days = (max(times) - min(times)) / timedelta(days=1) if times else 0.0
        return ShipMeetings(mmsi, name, dwt, sizes(met), sizes(here), days)

    return [
        assess_flow(around(event.vessel_a_mmsi, event), around(event.vessel_b_mmsi, event), cargo)
        for event, cargo in zip(events, cargoes)
    ]


async def add_event_types(session: AsyncSession, events: list[STSEventResponse]) -> list[STSEventResponse]:
    """Fill the type fields of API events from their stored draft evidence."""
    cargoes = [
        CargoAssessment(e.cargo_transfer or "unknown", e.cargo_from_mmsi, e.estimated_volume_barrels) for e in events
    ]
    for event, flow in zip(events, await classify_events(session, events, cargoes)):
        event.sts_type = flow.kind
        event.oil_from_mmsi = flow.from_mmsi
    return events
