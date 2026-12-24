"""Count each ship once: mark every record whose ship was heard later under another MMSI.

Records that are only probably the same ship are marked too. An IMO number belongs to one hull,
both records have a matching size, and they were never heard at the same time, so counting both
is almost surely wrong. The older record stays on the map and in search; only counts skip it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, NamedTuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.database import async_session
from app.models import Vessel, VesselIdentity
from app.services.hull_identity import load_hull

logger = logging.getLogger(__name__)

_RUN_EVERY_S = 15 * 60
_STARTUP_DELAY_S = 20


class Replacement(NamedTuple):
    mmsi: int  # the record heard last
    sure: bool


def is_latest_record(vessel_model: Any):
    """SQLAlchemy WHERE predicate for queries that count ships or their oil."""
    return vessel_model.superseded_by_mmsi.is_(None)


async def find_replaced_records(session: AsyncSession) -> dict[int, Replacement]:
    """``{old MMSI: the record that replaced it}``, from ships whose records share an IMO number."""
    own, other, other_vessel = aliased(VesselIdentity), aliased(VesselIdentity), aliased(Vessel)
    shares_imo = (
        select(own.mmsi)
        .join(other, (other.imo == own.imo) & (other.mmsi != own.mmsi))
        .join(other_vessel, other_vessel.mmsi == other.mmsi)
        .where(own.imo > 0)
    )
    candidates = (await session.execute(select(Vessel).where(Vessel.mmsi.in_(shares_imo)))).scalars().all()
    replaced: dict[int, Replacement] = {}
    grouped: set[int] = set()
    for vessel in candidates:
        if vessel.mmsi in grouped:
            continue
        hull = await load_hull(session, vessel)
        grouped.update(hull.mmsis)
        latest = hull.current.mmsi
        for mmsi in hull.mmsis:
            if mmsi != latest:
                replaced[mmsi] = Replacement(latest, not hull.probable & {mmsi, latest})
    return replaced


async def mark_replaced_records(session: AsyncSession) -> dict[int, Replacement]:
    replaced = await find_replaced_records(session)
    marked = dict(
        (
            await session.execute(
                select(Vessel.mmsi, Vessel.superseded_by_mmsi).where(Vessel.superseded_by_mmsi.isnot(None))
            )
        ).all()
    )
    wanted = {mmsi: replacement.mmsi for mmsi, replacement in replaced.items()}
    for mmsi in sorted(marked.keys() | wanted.keys()):  # In the order other writers lock rows
        if marked.get(mmsi) != wanted.get(mmsi):
            await session.execute(
                update(Vessel).where(Vessel.mmsi == mmsi).values(superseded_by_mmsi=wanted.get(mmsi))
            )
    return replaced


class ShipRecordMarker:
    async def run_periodic(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        while True:
            try:
                await self.mark()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Marking replaced ship records failed: {type(e).__name__}: {e}")
            await asyncio.sleep(_RUN_EVERY_S)

    async def mark(self) -> None:
        started = time.time()
        async with async_session() as session:
            replaced = await mark_replaced_records(session)
            await session.commit()
        probable = sorted(mmsi for mmsi, replacement in replaced.items() if not replacement.sure)
        logger.info(
            f"{len(replaced)} records belong to a ship heard later under another MMSI and are not counted, "
            f"{len(probable)} of them only probably: {probable[:50]} in {time.time() - started:.1f}s"
        )
