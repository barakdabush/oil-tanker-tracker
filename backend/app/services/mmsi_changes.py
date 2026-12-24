"""Silent records whose ship was heard later under another MMSI."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Vessel, VesselIdentity, VesselPosition
from app.services.hull_identity import load_hull

CHANGED_MMSI = "changed_mmsi"
PROBABLY_CHANGED_MMSI = "probably_changed_mmsi"


@dataclass(frozen=True)
class NewMmsi:
    """The first report of a ship under another MMSI after a record fell silent."""

    mmsi: int
    sure: bool  # False: only probably the same ship, so it proves nothing about the silence
    time: datetime
    lat: Optional[float]
    lon: Optional[float]


class MmsiChanges:
    """Remembers its answers, because the same silent records are asked about every scan."""

    _RECHECK_AFTER = timedelta(hours=1)

    def __init__(self) -> None:
        self._known: dict[int, tuple[datetime, datetime, Optional[NewMmsi]]] = {}

    def _remembered(self, record: Vessel, now: datetime) -> bool:
        if record.mmsi not in self._known:
            return False
        last_seen, checked_at, found = self._known[record.mmsi]
        is_final = found is not None and found.sure
        return last_seen == record.last_seen and (is_final or now - checked_at < self._RECHECK_AFTER)

    async def find(self, session: AsyncSession, silent: Sequence[Vessel], now: datetime) -> dict[int, NewMmsi]:
        """``{silent MMSI: where the ship was heard next}``."""
        unknown = [record for record in silent if not self._remembered(record, now)]
        suspects = await _share_an_imo_with_a_later_record(session, [record.mmsi for record in unknown])
        for record in unknown:
            found = await _heard_next(session, record) if record.mmsi in suspects else None
            self._known[record.mmsi] = (record.last_seen, now, found)
        self._known = {record.mmsi: self._known[record.mmsi] for record in silent}
        return {mmsi: found for mmsi, (_, _, found) in self._known.items() if found}


async def _share_an_imo_with_a_later_record(session: AsyncSession, mmsis: list[int]) -> set[int]:
    if not mmsis:
        return set()
    own, other = aliased(VesselIdentity), aliased(VesselIdentity)
    record, later = aliased(Vessel), aliased(Vessel)
    query = (
        select(own.mmsi)
        .join(other, (other.imo == own.imo) & (other.mmsi != own.mmsi))
        .join(record, record.mmsi == own.mmsi)
        .join(later, (later.mmsi == other.mmsi) & (later.last_seen > record.last_seen))
        .where(own.mmsi.in_(mmsis), own.imo > 0)
        .distinct()
    )
    return set((await session.execute(query)).scalars().all())


async def _heard_next(session: AsyncSession, record: Vessel) -> Optional[NewMmsi]:
    hull = await load_hull(session, record)
    others = set(hull.mmsis[1:])
    sure = others - hull.probable
    for mmsis in (sure, others & hull.probable):
        if not mmsis:
            continue
        query = (
            select(VesselPosition.mmsi, VesselPosition.time, VesselPosition.latitude, VesselPosition.longitude)
            .where(VesselPosition.mmsi.in_(mmsis), VesselPosition.time > record.last_seen)
            .order_by(VesselPosition.time)
            .limit(1)
        )
        first = (await session.execute(query)).first()
        if first:
            return NewMmsi(first.mmsi, mmsis is sure, first.time, first.latitude, first.longitude)
    return None
