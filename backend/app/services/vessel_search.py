"""Find ships by a name or MMSI they no longer use."""

from __future__ import annotations

from sqlalchemy import String, desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import VesselIdentity
from app.utils.mmsi_mid import is_valid_imo

_MAX_HITS = 500
_MAX_MMSIS_PER_IMO = 8  # An IMO sent by more ships than this is a placeholder


async def find_past_identities(session: AsyncSession, term: str) -> dict[int, str]:
    """``{mmsi: matching name, MMSI or IMO}`` for every MMSI of the ships that ever matched ``term``."""
    matches = [VesselIdentity.name.icontains(term, autoescape=True)]
    if term.isdigit():
        matches.append(VesselIdentity.mmsi.cast(String).contains(term))
        if is_valid_imo(int(term)):
            matches.append(VesselIdentity.imo == int(term))
    columns = (VesselIdentity.mmsi, VesselIdentity.imo, VesselIdentity.name)
    query = select(*columns).where(or_(*matches)).order_by(desc(VesselIdentity.last_seen)).limit(_MAX_HITS)
    found: dict[int, str] = {}
    label_by_imo: dict[int, str] = {}
    for mmsi, imo, name in (await session.execute(query)).all():
        label = name if term.lower() in name.lower() else f"MMSI {mmsi}" if term in str(mmsi) else f"IMO {imo}"
        found.setdefault(mmsi, label)
        if imo:
            label_by_imo.setdefault(imo, label)
    if not label_by_imo:
        return found
    query = select(VesselIdentity.mmsi, VesselIdentity.imo).where(VesselIdentity.imo.in_(label_by_imo)).distinct()
    mmsis_by_imo: dict[int, list[int]] = {}
    for mmsi, imo in (await session.execute(query)).all():
        mmsis_by_imo.setdefault(imo, []).append(mmsi)
    for imo, mmsis in mmsis_by_imo.items():
        if len(mmsis) <= _MAX_MMSIS_PER_IMO:
            for mmsi in mmsis:
                found.setdefault(mmsi, label_by_imo[imo])
    return found
