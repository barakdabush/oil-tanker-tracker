"""Stored positions of one tanker."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import VesselPosition
from app.utils.geo import despike_positions

TRACK_COLUMNS = (
    VesselPosition.mmsi,
    VesselPosition.time,
    VesselPosition.latitude,
    VesselPosition.longitude,
    VesselPosition.speed,
    VesselPosition.heading,
    VesselPosition.draft,
)


async def load_track(session: AsyncSession, mmsi: int, since: datetime, until: datetime) -> list:
    rows = (
        await session.execute(
            select(*TRACK_COLUMNS)
            .where(VesselPosition.mmsi == mmsi, VesselPosition.time.between(since, until))
            .order_by(VesselPosition.time.asc())
        )
    ).all()
    clean, _ = despike_positions(list(rows))
    return clean
