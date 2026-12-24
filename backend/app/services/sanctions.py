"""Which ships are on the US (OFAC) list, also after they changed their MMSI or name.

A ship is listed directly when its own IMO or MMSI is on the list. Otherwise it can carry the
listing of another record of the same hull, as joined by ``load_hull``. When that join is only
probable the match is not certain, and it must never be shown as plainly sanctioned.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import NamedTuple, Optional, Protocol

from sqlalchemy import or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import OfacSanctionedVessel, Vessel, VesselIdentity
from app.schemas import SanctionMatch
from app.services.hull_identity import load_hull
from app.services.ofac_fetcher import clean_ofac_program
from app.types.hull import Hull

logger = logging.getLogger(__name__)

_REFRESH_EVERY_S = 15 * 60
_RETRY_AFTER_S = 60

_carried: dict[int, SanctionMatch] = {}  # Ships listed only through another record; a few at most


class Ship(Protocol):
    mmsi: int
    imo: Optional[int]


class _Listing(NamedTuple):
    name: str
    program: str
    imo: Optional[int]


@dataclass(frozen=True)
class _Listings:
    by_imo: dict[int, _Listing]
    by_mmsi: dict[int, _Listing]

    def direct(self, ship: Ship) -> Optional[SanctionMatch]:
        if ship.imo in self.by_imo:
            return _match(self.by_imo[ship.imo], "imo", ship.imo)
        if ship.mmsi in self.by_mmsi:
            return _match(self.by_mmsi[ship.mmsi], "mmsi", ship.mmsi)
        return None


def _match(
    listing: _Listing, matched_on: str, number: int, same_ship_mmsi: Optional[int] = None, certain: bool = True
) -> SanctionMatch:
    return SanctionMatch(
        certain=certain,
        program=listing.program,
        listed_name=listing.name,
        matched_on=matched_on,
        matched_number=number,
        same_ship_mmsi=same_ship_mmsi,
    )


async def _load_listings(session: AsyncSession, imos: Collection[int], mmsis: Collection[int]) -> _Listings:
    columns = (
        OfacSanctionedVessel.imo, OfacSanctionedVessel.mmsi, OfacSanctionedVessel.name, OfacSanctionedVessel.program
    )
    query = select(*columns).where(
        or_(OfacSanctionedVessel.imo.in_(imos), OfacSanctionedVessel.mmsi.in_(mmsis))
    )
    by_imo, by_mmsi = {}, {}
    for imo, mmsi, name, program in (await session.execute(query)).all():
        listing = _Listing(name, clean_ofac_program(program) or "OFAC SDN", imo)
        if imo:
            by_imo[imo] = listing
        if mmsi:
            by_mmsi[mmsi] = listing
    return _Listings(by_imo, by_mmsi)


def _match_hull(vessel: Ship, hull: Hull, listings: _Listings) -> Optional[SanctionMatch]:
    direct = listings.direct(vessel)
    if direct:
        return direct
    others = sorted(hull.ids[1:], key=lambda ship: ship.mmsi in hull.probable)  # Certain ones first
    if hull.imo in listings.by_imo:  # An IMO the ship sent before; our record of it has none now
        listing = listings.by_imo[hull.imo]
        if not others:
            return _match(listing, "imo", hull.imo)
        return _match(listing, "imo", hull.imo, others[0].mmsi, others[0].mmsi not in hull.probable)
    for ship in others:
        listing = listings.by_mmsi.get(ship.mmsi)
        # A listing with another IMO is about a ship that used this MMSI before
        if listing and listing.imo in (None, hull.imo):
            return _match(listing, "mmsi", ship.mmsi, ship.mmsi, ship.mmsi not in hull.probable)
    return None


async def find_hull_sanction(session: AsyncSession, vessel: Ship, hull: Hull) -> Optional[SanctionMatch]:
    """Check one ship, whose hull is already loaded, against the list."""
    imos = {imo for imo in (vessel.imo, hull.imo) if imo}
    return _match_hull(vessel, hull, await _load_listings(session, imos, hull.mmsis))


async def is_surely_sanctioned(session: AsyncSession, vessels: Iterable[Vessel]) -> bool:
    for vessel in vessels:
        match = await find_hull_sanction(session, vessel, await load_hull(session, vessel))
        if match and match.certain:
            return True
    return False


async def find_sanctions(session: AsyncSession, ships: Collection[Ship]) -> dict[int, SanctionMatch]:
    """``{mmsi: match}`` for many ships in one query. Listings of other records can be 15 minutes old."""
    if not ships:
        return {}
    listings = await _load_listings(session, {s.imo for s in ships if s.imo}, {s.mmsi for s in ships})
    found = {ship.mmsi: listings.direct(ship) or _carried.get(ship.mmsi) for ship in ships}
    return {mmsi: match for mmsi, match in found.items() if match}


def carried_sanctions() -> dict[int, SanctionMatch]:
    """Ships that are on the list only through another record of the same hull."""
    return dict(_carried)


async def _find_carried(session: AsyncSession) -> dict[int, SanctionMatch]:
    """Only ships that ever shared an IMO with a listed one need the slower hull check."""
    listed_imos = select(OfacSanctionedVessel.imo).where(OfacSanctionedVessel.imo.isnot(None))
    listed_mmsis = select(OfacSanctionedVessel.mmsi).where(OfacSanctionedVessel.mmsi.isnot(None))
    imos = union(
        listed_imos,
        select(VesselIdentity.imo).where(VesselIdentity.mmsi.in_(listed_mmsis), VesselIdentity.imo > 0),
    )
    query = select(Vessel).where(
        Vessel.mmsi.in_(select(VesselIdentity.mmsi).where(VesselIdentity.imo.in_(imos))),
        or_(Vessel.imo.is_(None), Vessel.imo.not_in(listed_imos)),
        Vessel.mmsi.not_in(listed_mmsis),
    )
    found = {}
    for vessel in (await session.execute(query)).scalars().all():
        match = await find_hull_sanction(session, vessel, await load_hull(session, vessel))
        if match:
            found[vessel.mmsi] = match
    return found


async def refresh_carried_sanctions() -> None:
    global _carried
    async with async_session() as session:
        _carried = await _find_carried(session)
    certain = sum(match.certain for match in _carried.values())
    logger.info(f"Sanctions follow {certain} ships to another MMSI, and possibly {len(_carried) - certain} more")


async def keep_carried_sanctions_fresh() -> None:
    while True:
        try:
            await refresh_carried_sanctions()
            await asyncio.sleep(_REFRESH_EVERY_S)
        except Exception as e:
            logger.warning(f"Could not refresh sanctions of ships with several MMSIs: {type(e).__name__}: {e}")
            await asyncio.sleep(_RETRY_AFTER_S)
