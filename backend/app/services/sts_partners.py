"""Whom each tanker has met lately, which shows what it does for a living."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Vessel
from app.services.sts_event_filter import load_valid_sts_events
from app.types.sts import ShipMeetings
from app.utils.cargo import estimate_dwt_from_dimensions

_CACHE_SECONDS = 15 * 60  # Reading every recent event takes about a second
_cached: Optional[tuple[float, dict[int, set[int]]]] = None


async def _partners_by_ship(session: AsyncSession) -> dict[int, set[int]]:
    """Distinct ships met by each ship, from events that pass the usual false-alarm filters."""
    global _cached
    if _cached and time.monotonic() - _cached[0] < _CACHE_SECONDS:
        return _cached[1]
    since = datetime.now(timezone.utc) - timedelta(days=settings.STS_ROLE_WINDOW_DAYS)
    partners: dict[int, set[int]] = defaultdict(set)
    for event in await load_valid_sts_events(session, start=since):
        if event.status != "dismissed":
            partners[event.vessel_a_mmsi].add(event.vessel_b_mmsi)
            partners[event.vessel_b_mmsi].add(event.vessel_a_mmsi)
    _cached = (time.monotonic(), dict(partners))
    return _cached[1]


def _dwt(ship) -> Optional[float]:
    return ship.dwt or estimate_dwt_from_dimensions(ship.length, ship.beam)


async def load_ship_meetings(session: AsyncSession, vessels: Sequence[Vessel]) -> list[ShipMeetings]:
    partners = await _partners_by_ship(session)
    wanted = {mmsi for vessel in vessels for mmsi in partners.get(vessel.mmsi, ())}
    rows = (
        await session.execute(
            select(Vessel.mmsi, Vessel.dwt, Vessel.length, Vessel.beam).where(Vessel.mmsi.in_(wanted))
        )
    ).all()
    sizes = {row.mmsi: _dwt(row) for row in rows}
    return [
        ShipMeetings(
            mmsi=vessel.mmsi,
            name=vessel.name or f"MMSI {vessel.mmsi}",
            dwt=_dwt(vessel),
            destination=vessel.destination,
            partner_dwts=tuple(sizes.get(mmsi) for mmsi in partners.get(vessel.mmsi, ())),
        )
        for vessel in vessels
    ]
