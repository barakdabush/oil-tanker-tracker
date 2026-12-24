"""Join the records of one ship that changed its name or MMSI.

The IMO number stays with the hull for life, so it is the only thing that joins two records.
A ship can broadcast another ship's IMO. A record is therefore left out when its size differs,
when it now reports a different IMO, or when the two were heard in places too far apart for one
ship to sail between.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vessel, VesselIdentity, VesselPosition
from app.services.hormuz_now_ingestion import are_lengths_compatible, normalize_vessel_name
from app.types.hull import Hull, OtherIdentity, ShipId
from app.utils.geo import is_plausible_move
from app.utils.mmsi_mid import flag_from_mmsi, is_valid_imo

_MAX_RECORDS = 8  # An IMO sent by more ships than this is a placeholder
_CHECKED_PERIOD = timedelta(days=180)
_MIN_NAME_PERIOD = timedelta(hours=1)  # A shorter one is usually a garbled message


def _latest_imo(rows: Iterable[VesselIdentity], mmsi: int) -> Optional[int]:
    own = [row for row in rows if row.mmsi == mmsi and row.imo]
    return max(own, key=lambda row: row.last_seen).imo if own else None


def one_track(fixes: Sequence) -> bool:
    """Whether positions of two MMSIs, in time order, could come from one ship."""
    handovers = [(a, b) for a, b in zip(fixes, fixes[1:]) if a.mmsi != b.mmsi]
    possible = sum(
        is_plausible_move(a.latitude, a.longitude, a.time, b.latitude, b.longitude, b.time) for a, b in handovers
    )
    return possible * 2 >= len(handovers)


async def _load_identities(session: AsyncSession, vessel: Vessel) -> list[VesselIdentity]:
    """Rows of this MMSI, and of every MMSI that ever reported one of its IMOs."""
    known = select(VesselIdentity.imo).where(VesselIdentity.mmsi == vessel.mmsi, VesselIdentity.imo > 0)
    same_imo = select(VesselIdentity.mmsi).where(
        or_(VesselIdentity.imo.in_(known), VesselIdentity.imo == (vessel.imo or -1))
    )
    query = select(VesselIdentity).where(or_(VesselIdentity.mmsi == vessel.mmsi, VesselIdentity.mmsi.in_(same_imo)))
    return list((await session.execute(query)).scalars().all())


async def _heard_as_one_ship(session: AsyncSession, mmsis: tuple[int, int]) -> bool:
    since = datetime.now(timezone.utc) - _CHECKED_PERIOD
    fixes = (
        await session.execute(
            select(VesselPosition.mmsi, VesselPosition.time, VesselPosition.latitude, VesselPosition.longitude)
            .where(VesselPosition.mmsi.in_(mmsis), VesselPosition.time >= since)
            .order_by(VesselPosition.time.asc())
        )
    ).all()
    return one_track(fixes)


async def _same_ship_records(session: AsyncSession, vessel: Vessel, imo: int, rows: list[VesselIdentity]) -> list[Vessel]:
    mmsis = {row.mmsi for row in rows if row.mmsi != vessel.mmsi and _latest_imo(rows, row.mmsi) == imo}
    if not mmsis or len(mmsis) >= _MAX_RECORDS:
        return []
    records = (await session.execute(select(Vessel).where(Vessel.mmsi.in_(mmsis)).order_by(Vessel.mmsi))).scalars().all()
    return [
        record
        for record in records
        if are_lengths_compatible(vessel.length, record.length, min_tol_m=15.0, rel_tol=0.1)
        and await _heard_as_one_ship(session, (vessel.mmsi, record.mmsi))
    ]


def other_identities(vessel: Vessel, rows: Iterable[VesselIdentity]) -> tuple[OtherIdentity, ...]:
    """Every other MMSI and name of the ship, newest first."""
    shown = (vessel.mmsi, normalize_vessel_name(vessel.name))
    periods: dict[tuple[int, str], list[VesselIdentity]] = {}
    for row in rows:
        periods.setdefault((row.mmsi, normalize_vessel_name(row.name)), []).append(row)
    shown_until = max((row.last_seen for row in periods.pop(shown, ())), default=vessel.last_seen)
    found = []
    for (mmsi, name), seen in periods.items():
        first, last = min(row.first_seen for row in seen), max(row.last_seen for row in seen)
        if mmsi == vessel.mmsi and (not name or last - first < _MIN_NAME_PERIOD):
            continue
        newer = shown_until is not None and last > shown_until
        found.append(OtherIdentity(mmsi, seen[-1].name or None, flag_from_mmsi(mmsi), first, last, newer))
    return tuple(sorted(found, key=lambda identity: identity.last_seen, reverse=True))


async def load_hull(session: AsyncSession, vessel: Vessel) -> Hull:
    """The ship behind ``vessel``, with every other record that is surely the same hull."""
    rows = await _load_identities(session, vessel)
    own_imo = vessel.imo if is_valid_imo(vessel.imo) else None
    imo = own_imo or _latest_imo(rows, vessel.mmsi)
    records = await _same_ship_records(session, vessel, imo, rows) if imo else []
    shared = any(row.mmsi != vessel.mmsi and row.imo == imo for row in rows)
    if not own_imo and shared and not records:
        imo = None  # Cleared from the record because it belongs to another ship
    everyone = [vessel, *records]
    mmsis = {record.mmsi for record in everyone}
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return Hull(
        ids=tuple(ShipId(record.mmsi, imo or record.imo) for record in everyone),
        current=max(everyone, key=lambda record: record.last_seen or oldest),
        others=other_identities(vessel, (row for row in rows if row.mmsi in mmsis)),
    )
