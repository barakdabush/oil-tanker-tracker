"""Join the records of one ship that changed its name or MMSI.

The IMO number stays with the hull for life, so it is the only thing that joins two records.
A ship can broadcast another ship's IMO. A record is therefore left out when its size differs,
when it now reports a different IMO, when the two were heard in places too far apart for one
ship to sail between, or when both were heard at the same time far apart. After a long silence
a ship could have sailed anywhere, so that record is joined but marked as probable. An MMSI we never heard ourselves (Global Fishing Watch lists it) has no
positions to check, so it is only listed by name.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vessel, VesselIdentity, VesselPosition
from app.services.hormuz_now_ingestion import are_lengths_compatible, normalize_vessel_name
from app.types.hull import Hull, OtherIdentity, ShipId
from app.utils.geo import haversine_km, is_plausible_move
from app.utils.mmsi_mid import flag_from_mmsi, is_valid_imo

_MAX_RECORDS = 8  # An IMO sent by more ships than this is a placeholder
_CHECKED_PERIOD = timedelta(days=180)
_MIN_NAME_PERIOD = timedelta(hours=1)  # A shorter one is usually a garbled message
_MAX_SPEED_KNOTS = 25.0  # Above any tanker, with room for position errors
_PROVING_SILENCE = timedelta(days=7)  # After a longer one, almost any move is possible
_SAME_TIME = timedelta(hours=12)  # Reports this close around another one show where the ship was
_APART_KM = 50.0

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)

Match = Literal["same", "probable", "different"]


def _latest_imo(rows: Iterable[VesselIdentity], mmsi: int) -> Optional[int]:
    own = [row for row in rows if row.mmsi == mmsi and row.imo]
    return max(own, key=lambda row: row.last_seen).imo if own else None


def _heard_apart(before, fix, after) -> bool:
    """Whether the other MMSI, heard just before and after ``fix``, was somewhere else at that moment."""
    span = after.time - before.time
    share = (fix.time - before.time) / span if span else 0.0
    lon_step = (after.longitude - before.longitude + 180.0) % 360.0 - 180.0
    lat = before.latitude + (after.latitude - before.latitude) * share
    return haversine_km(lat, before.longitude + lon_step * share, fix.latitude, fix.longitude) > _APART_KM


def _same_time_checks(fixes: Sequence) -> list[bool]:
    """One answer per fix that lies between two close reports of the other MMSI: were they apart?"""
    following: list = [None] * len(fixes)
    for i in range(len(fixes) - 2, -1, -1):
        following[i] = fixes[i + 1] if fixes[i + 1].mmsi != fixes[i].mmsi else following[i + 1]
    checks, previous = [], None
    for i, fix in enumerate(fixes):
        if i and fixes[i - 1].mmsi != fix.mmsi:
            previous = fixes[i - 1]
        if previous and following[i] and following[i].time - previous.time <= _SAME_TIME:
            checks.append(_heard_apart(previous, fix, following[i]))
    return checks


def compare_tracks(fixes: Sequence) -> Match:
    """Whether positions of two MMSIs, in time order, could come from one ship.

    One bad position must not split a ship, so the majority decides.
    """
    handovers = [(a, b) for a, b in zip(fixes, fixes[1:]) if a.mmsi != b.mmsi]
    if not handovers:
        return "probable"
    possible = sum(
        is_plausible_move(
            a.latitude, a.longitude, a.time, b.latitude, b.longitude, b.time, max_speed_knots=_MAX_SPEED_KNOTS
        )
        for a, b in handovers
    )
    apart = _same_time_checks(fixes)
    if possible * 2 < len(handovers) or (apart and sum(apart) * 2 >= len(apart)):
        return "different"
    return "same" if min(b.time - a.time for a, b in handovers) <= _PROVING_SILENCE else "probable"


async def _load_identities(session: AsyncSession, vessel: Vessel) -> list[VesselIdentity]:
    """Rows of this MMSI, and of every MMSI that ever reported one of its IMOs."""
    known = select(VesselIdentity.imo).where(VesselIdentity.mmsi == vessel.mmsi, VesselIdentity.imo > 0)
    same_imo = select(VesselIdentity.mmsi).where(
        or_(VesselIdentity.imo.in_(known), VesselIdentity.imo == (vessel.imo or -1))
    )
    query = select(VesselIdentity).where(or_(VesselIdentity.mmsi == vessel.mmsi, VesselIdentity.mmsi.in_(same_imo)))
    return list((await session.execute(query)).scalars().all())


async def _compare_records(session: AsyncSession, mmsis: tuple[int, int]) -> Match:
    """Reads only the reports where one MMSI takes over from the other."""
    since = datetime.now(timezone.utc) - _CHECKED_PERIOD
    fixes = (
        select(
            VesselPosition.mmsi,
            VesselPosition.time,
            VesselPosition.latitude,
            VesselPosition.longitude,
            func.lag(VesselPosition.mmsi).over(order_by=VesselPosition.time).label("mmsi_before"),
            func.lead(VesselPosition.mmsi).over(order_by=VesselPosition.time).label("mmsi_after"),
        )
        .where(VesselPosition.mmsi.in_(mmsis), VesselPosition.time >= since)
        .subquery()
    )
    query = (
        select(fixes)
        .where(or_(fixes.c.mmsi_before != fixes.c.mmsi, fixes.c.mmsi_after != fixes.c.mmsi))
        .order_by(fixes.c.time)
    )
    return compare_tracks((await session.execute(query)).all())


async def _load_vessels(session: AsyncSession, mmsis: set[int]) -> list[Vessel]:
    if not mmsis:
        return []
    query = select(Vessel).where(Vessel.mmsi.in_(mmsis)).order_by(Vessel.mmsi)
    return list((await session.execute(query)).scalars().all())


async def _match_records(session: AsyncSession, one: Vessel, other: Vessel) -> Match:
    if not are_lengths_compatible(one.length, other.length, min_tol_m=15.0, rel_tol=0.1):
        return "different"
    return await _compare_records(session, (one.mmsi, other.mmsi))


async def _same_ship_records(
    session: AsyncSession, vessel: Vessel, candidates: list[Vessel]
) -> list[tuple[Vessel, Match]]:
    """The candidates on the same hull as ``vessel``.

    All records of the IMO are sorted into hulls together, newest first, so the answer does not
    depend on which record was asked for. A record next to a sure match of a sure match is sure too.
    """
    if not candidates or len(candidates) >= _MAX_RECORDS:
        return []
    hulls: list[list[Vessel]] = []
    sure: dict[int, set[int]] = {}
    for record in sorted([vessel, *candidates], key=lambda r: (r.last_seen or _OLDEST, r.mmsi), reverse=True):
        for hull in hulls:
            matches = {}
            for member in hull:
                matches[member.mmsi] = await _match_records(session, member, record)
                if matches[member.mmsi] == "different":
                    break
            else:
                hull.append(record)
                sure[record.mmsi] = {mmsi for mmsi, match in matches.items() if match == "same"}
                for mmsi in sure[record.mmsi]:
                    sure[mmsi].add(record.mmsi)
                break
        else:
            hulls.append([record])
            sure[record.mmsi] = set()

    reached, waiting = {vessel.mmsi}, [vessel.mmsi]
    while waiting:
        new = sure[waiting.pop()] - reached
        reached |= new
        waiting.extend(new)
    own = next(hull for hull in hulls if vessel in hull)
    return [(r, "same" if r.mmsi in reached else "probable") for r in own if r is not vessel]


def other_identities(
    vessel: Vessel, rows: Iterable[VesselIdentity], probable: Collection[int] = ()
) -> tuple[OtherIdentity, ...]:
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
        source = "ais" if any(row.source == "ais" for row in seen) else "gfw"
        spelling = max((row.name for row in seen), key=len)  # Some sources drop the spaces
        flag = flag_from_mmsi(mmsi)
        found.append(OtherIdentity(mmsi, spelling or None, flag, first, last, newer, source, mmsi in probable))
    return tuple(sorted(found, key=lambda identity: identity.last_seen, reverse=True))


async def load_hull(session: AsyncSession, vessel: Vessel) -> Hull:
    """The ship behind ``vessel``, with every other record of the same hull."""
    rows = await _load_identities(session, vessel)
    own_imo = vessel.imo if is_valid_imo(vessel.imo) else None
    imo = own_imo or _latest_imo(rows, vessel.mmsi)
    mmsis = {row.mmsi for row in rows if imo and row.mmsi != vessel.mmsi and _latest_imo(rows, row.mmsi) == imo}
    candidates = await _load_vessels(session, mmsis)
    matches = await _same_ship_records(session, vessel, candidates)
    records = [record for record, _ in matches]
    probable = frozenset(record.mmsi for record, match in matches if match == "probable")
    never_heard = mmsis - {candidate.mmsi for candidate in candidates}
    if not own_imo and candidates and not records:
        imo, never_heard = None, set()  # Cleared from the record because it belongs to another ship
    everyone = [vessel, *records]
    listed = {record.mmsi for record in everyone} | never_heard
    return Hull(
        ids=tuple(ShipId(record.mmsi, imo or record.imo) for record in everyone),
        current=max(everyone, key=lambda record: record.last_seen or _OLDEST),
        others=other_identities(vessel, (row for row in rows if row.mmsi in listed), probable),
        probable=probable,
    )
