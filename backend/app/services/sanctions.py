"""Which ships are on a sanctions list (US or UK), also after they changed their MMSI or name.

Every list is checked by the same rules, one by one, and a ship can be on several. The UK list has no MMSI
numbers, so what is said below about a listing by MMSI only happens with the US list.

A ship is listed directly when its own IMO or MMSI is on the list. Otherwise it can carry the
listing of another record of the same hull, as joined by ``load_hull``. When that join is only
probable the match is not certain, and it must never be shown as plainly sanctioned.

An MMSI can pass to another ship, but an IMO number cannot. A listing by MMSI is therefore refused
when the listing and the ship have different IMO numbers. When one of them has no IMO number, the
name or call sign must match too, or the ship is only possibly sanctioned. A listed ship could also send a false IMO
to get this treatment, so one that recently sent the listed IMO itself stays possibly sanctioned.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from typing import NamedTuple, Optional, Protocol

from sqlalchemy import ColumnElement, and_, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import Vessel, VesselIdentity, VesselPosition
from app.schemas import SanctionMatch
from app.services.hormuz_now_ingestion import normalize_vessel_name
from app.services.hull_identity import load_hull
from app.services.sanctions_lists import LISTINGS, LISTS, plain_program
from app.types.hull import Hull
from app.utils.geo import is_plausible_move
from app.utils.mmsi_mid import is_valid_imo

logger = logging.getLogger(__name__)

_REFRESH_EVERY_S = 15 * 60
_RETRY_AFTER_S = 60
_MAX_LOGGED = 50
_MIN_CALLSIGN = 3  # Shorter ones are garbled or placeholders

# An MMSI passes to another ship only after months, so a faster change of IMO is the same transmitter
_IMO_SWITCH = timedelta(days=7)
_AROUND_SWITCH = timedelta(days=1)


class _Checked(NamedTuple):
    imo: Optional[int]
    matches: dict[str, Optional[SanctionMatch]]  # by list; None for a refused MMSI


# Answers that need more than the ship's own numbers: listed through another record or an earlier
# IMO. A few hundred at most.
_checked: dict[int, _Checked] = {}


class Ship(Protocol):
    mmsi: int
    imo: Optional[int]
    name: Optional[str]
    callsign: Optional[str]


class ShipDetails(NamedTuple):
    mmsi: int
    imo: Optional[int]
    name: Optional[str]
    callsign: Optional[str]


class _Listing(NamedTuple):
    listed_by: str
    name: str
    program: str
    imo: Optional[int]
    callsign: Optional[str] = None
    measures: Optional[str] = None
    listed_since: Optional[date] = None


@dataclass(frozen=True)
class _Listings:
    """The entries of one list."""

    by_imo: dict[int, _Listing]
    by_mmsi: dict[int, _Listing]

    def by_own_imo(self, ship: Ship) -> Optional[SanctionMatch]:
        return _match(self.by_imo[ship.imo], "imo", ship.imo) if ship.imo in self.by_imo else None

    def by_own_mmsi(self, ship: Ship, imo: Optional[int]) -> Optional[SanctionMatch]:
        """``imo`` is the best known one of the ship."""
        listing = self.by_mmsi.get(ship.mmsi)
        if not listing or _is_other_ship(listing, imo):
            return None
        if imo and imo == listing.imo:
            confirmed_by = "imo"
        elif _same_text(normalize_vessel_name, ship.name, listing.name):
            confirmed_by = "name"
        else:
            confirmed_by = "callsign" if _same_text(_normalize_callsign, ship.callsign, listing.callsign) else None
        return _match(listing, "mmsi", ship.mmsi, certain=confirmed_by is not None, confirmed_by=confirmed_by)


def _normalize_callsign(callsign: Optional[str]) -> str:
    letters = re.sub(r"[^A-Z0-9]", "", (callsign or "").upper())
    return letters if len(letters) >= _MIN_CALLSIGN and len(set(letters)) > 1 else ""


def _same_text(normalize: Callable[[Optional[str]], str], one: Optional[str], other: Optional[str]) -> bool:
    return bool(normalize(one)) and normalize(one) == normalize(other)


def _is_other_ship(listing: _Listing, imo: Optional[int]) -> bool:
    return is_valid_imo(listing.imo) and is_valid_imo(imo) and listing.imo != imo


def _match(
    listing: _Listing,
    matched_on: str,
    number: int,
    same_ship_mmsi: Optional[int] = None,
    certain: bool = True,
    confirmed_by: Optional[str] = None,
) -> SanctionMatch:
    return SanctionMatch(
        listed_by=listing.listed_by,
        certain=certain,
        program=listing.program,
        listed_name=listing.name,
        matched_on=matched_on,
        matched_number=number,
        confirmed_by="imo" if matched_on == "imo" else confirmed_by,
        same_ship_mmsi=same_ship_mmsi,
        measures=listing.measures,
        listed_since=listing.listed_since,
    )


def _combine(matches: Iterable[SanctionMatch]) -> Optional[SanctionMatch]:
    """One answer for all lists: the surest match, with the others in ``also_listed``. ``matches`` are in the order of LISTS."""
    best, *others = sorted(matches, key=lambda match: not match.certain) or [None]
    return best.model_copy(update={"also_listed": others}) if others else best


async def _load_listings(session: AsyncSession, imos: Collection[int], mmsis: Collection[int]) -> dict[str, _Listings]:
    """The entries with these numbers, by list."""
    query = select(LISTINGS).where(or_(LISTINGS.c.imo.in_(imos), LISTINGS.c.mmsi.in_(mmsis)))
    found = {name: _Listings({}, {}) for name in LISTS}
    for listed_by, imo, mmsi, name, program, callsign, measures, since in (await session.execute(query)).all():
        listing = _Listing(listed_by, name, plain_program(listed_by, program), imo, callsign, measures, since)
        if imo:
            found[listed_by].by_imo[imo] = listing
        if mmsi:
            found[listed_by].by_mmsi[mmsi] = listing
    return found


def _match_hull(vessel: Ship, hull: Hull, listings: _Listings) -> Optional[SanctionMatch]:
    own = listings.by_own_imo(vessel) or listings.by_own_mmsi(vessel, vessel.imo or hull.imo)
    if own:
        return own
    others = sorted(hull.ids[1:], key=lambda ship: ship.mmsi in hull.probable)  # Certain ones first
    if hull.imo in listings.by_imo:  # An IMO the ship sent before; our record of it has none now
        listing = listings.by_imo[hull.imo]
        if not others:
            return _match(listing, "imo", hull.imo)
        return _match(listing, "imo", hull.imo, others[0].mmsi, others[0].mmsi not in hull.probable)
    for ship in others:
        listing = listings.by_mmsi.get(ship.mmsi)
        if listing and not _is_other_ship(listing, hull.imo):
            names = [other.name for other in hull.others if other.mmsi == ship.mmsi and other.source == "ais"]
            named = any(_same_text(normalize_vessel_name, name, listing.name) for name in names)
            certain = named and ship.mmsi not in hull.probable
            return _match(listing, "mmsi", ship.mmsi, ship.mmsi, certain, "name" if named else None)
    return None


async def _switched_imo(session: AsyncSession, mmsi: int, listed_imo: int, imo: int) -> bool:
    """Whether the ship itself sent the listed IMO just before or after its present one.

    Only what we heard counts: other sources also know who used the MMSI years ago.
    """
    query = select(VesselIdentity.imo, VesselIdentity.first_seen, VesselIdentity.last_seen).where(
        VesselIdentity.mmsi == mmsi, VesselIdentity.source == "ais", VesselIdentity.imo.in_((listed_imo, imo))
    )
    periods: dict[int, list] = {}
    for sent, first, last in (await session.execute(query)).all():
        periods.setdefault(sent, []).append((first, last))
    if len(periods) < 2:
        return False
    # The two periods closest to each other, as (silence, start, end) of the change between them
    silence, start, end = min(
        (max(a[0], b[0]) - min(a[1], b[1]), min(a[1], b[1]), max(a[0], b[0]))
        for a in periods[listed_imo]
        for b in periods[imo]
    )
    if silence > _IMO_SWITCH:
        return False
    start, end = min(start, end) - _AROUND_SWITCH, max(start, end) + _AROUND_SWITCH
    track = (
        await session.execute(
            select(VesselPosition.latitude, VesselPosition.longitude, VesselPosition.time)
            .where(VesselPosition.mmsi == mmsi, VesselPosition.time.between(start, end))
            .order_by(VesselPosition.time)
        )
    ).all()
    moves = [is_plausible_move(*a, *b) for a, b in pairwise(track)]
    return sum(moves) * 2 >= len(moves)


async def find_hull_listings(session: AsyncSession, vessel: Ship, hull: Hull) -> dict[str, SanctionMatch]:
    """Check one ship, whose hull is already loaded: ``{list: match}``."""
    imo = vessel.imo or hull.imo
    by_list = await _load_listings(session, {n for n in (vessel.imo, hull.imo) if n}, hull.mmsis)
    found = {}
    for name, listings in by_list.items():
        match = _match_hull(vessel, hull, listings)
        listing = listings.by_mmsi.get(vessel.mmsi)
        if not match and listing and await _switched_imo(session, vessel.mmsi, listing.imo, imo):
            match = _match(listing, "imo", listing.imo, certain=False)
        if match:
            found[name] = match
    return found


async def find_hull_sanction(session: AsyncSession, vessel: Ship, hull: Hull) -> Optional[SanctionMatch]:
    """Check one ship, whose hull is already loaded, against all lists."""
    return _combine((await find_hull_listings(session, vessel, hull)).values())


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
    by_list = await _load_listings(session, {s.imo for s in ships if s.imo}, {s.mmsi for s in ships})
    found = {}
    for ship in ships:
        checked = _checked.get(ship.mmsi)
        matches = []
        for name, listings in by_list.items():
            match = listings.by_own_imo(ship)
            if not match:
                match = checked.matches.get(name) if checked else listings.by_own_mmsi(ship, ship.imo)
            if match:
                matches.append(match)
        if match := _combine(matches):
            found[ship.mmsi] = match
    return found


def _is_plain(mmsi: int, checked: _Checked, match: SanctionMatch) -> bool:
    """Whether the ship's present IMO or MMSI is itself on the list, and surely."""
    return match.certain and match.matched_number in (mmsi, checked.imo)


def carried_sanctions() -> dict[int, SanctionMatch]:
    """Ships that are, or may be, on a list, but on none plainly by their present IMO or MMSI."""
    carried = {}
    for mmsi, checked in _checked.items():
        matches = [match for match in checked.matches.values() if match]
        if matches and not any(_is_plain(mmsi, checked, match) for match in matches):
            carried[mmsi] = _combine(matches)
    return carried


def refused_mmsis() -> list[int]:
    """Ships whose MMSI is on a list for another ship, with another IMO."""
    return sorted(mmsi for mmsi, checked in _checked.items() if None in checked.matches.values())


def _needs_check(listed_by: str) -> ColumnElement[bool]:
    """Ships with a listed MMSI, or that ever shared an IMO with a listed one, but whose own IMO is not listed."""
    listed_imos = select(LISTINGS.c.imo).where(LISTINGS.c.listed_by == listed_by, LISTINGS.c.imo.isnot(None))
    listed_mmsis = select(LISTINGS.c.mmsi).where(LISTINGS.c.listed_by == listed_by, LISTINGS.c.mmsi.isnot(None))
    imos = union(
        listed_imos,
        select(VesselIdentity.imo).where(VesselIdentity.mmsi.in_(listed_mmsis), VesselIdentity.imo > 0),
    )
    return and_(
        or_(
            Vessel.mmsi.in_(select(VesselIdentity.mmsi).where(VesselIdentity.imo.in_(imos))),
            Vessel.mmsi.in_(listed_mmsis),
        ),
        or_(Vessel.imo.is_(None), Vessel.imo.not_in(listed_imos)),
    )


async def _check_ships(session: AsyncSession) -> dict[int, _Checked]:
    """The slower check, for the ships that need it on any list."""
    mmsis_on_lists: dict[int, set[str]] = {}
    for listed_by, mmsi in (
        await session.execute(select(LISTINGS.c.listed_by, LISTINGS.c.mmsi).where(LISTINGS.c.mmsi.isnot(None)))
    ).all():
        mmsis_on_lists.setdefault(mmsi, set()).add(listed_by)
    query = select(Vessel).where(or_(*map(_needs_check, LISTS)))
    found = {}
    for vessel in (await session.execute(query)).scalars().all():
        matches = await find_hull_listings(session, vessel, await load_hull(session, vessel))
        refused = {name: None for name in mmsis_on_lists.get(vessel.mmsi, ()) if name not in matches}
        if matches or refused:
            found[vessel.mmsi] = _Checked(vessel.imo, matches | refused)
    return found


async def refresh_checked_ships() -> None:
    global _checked
    async with async_session() as session:
        _checked = await _check_ships(session)
    carried, refused = carried_sanctions(), refused_mmsis()
    certain = sum(match.certain for match in carried.values())
    logger.info(
        f"Sanctions follow {certain} ships to another MMSI; {len(carried) - certain} ships are possibly sanctioned. "
        f"Refused {len(refused)} listed MMSIs now used by a ship with another IMO: {refused[:_MAX_LOGGED]}"
    )


async def keep_checked_ships_fresh() -> None:
    while True:
        try:
            await refresh_checked_ships()
            await asyncio.sleep(_REFRESH_EVERY_S)
        except Exception as e:
            logger.warning(f"Could not check ships against the sanctions lists: {type(e).__name__}: {e}")
            await asyncio.sleep(_RETRY_AFTER_S)
