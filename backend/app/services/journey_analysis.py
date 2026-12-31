"""Explain one tanker's recent voyage: where it stopped, where it sailed, whom it met."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from statistics import median

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Port, Vessel, VesselPosition
from app.schemas import SanctionMatch
from app.services.ais_tracks import TRACK_COLUMNS, load_track
from app.services.destination_resolver import load_ports_from_file
from app.services.hormuz_now_ingestion import is_self_sts_pair
from app.services.hull_identity import load_hull
from app.services.journey_passages import add_passages
from app.services.sanctions import find_hull_sanction
from app.services.sts_evidence import draft_change
from app.services.sts_meetings import find_stored_event
from app.types.hull import Hull
from app.utils.cargo import sourced_dwt
from app.utils.geo import haversine_km
from app.utils.journey import (
    find_stops,
    load_state,
    meeting_verdict,
    meeting_window,
    sailing_leg,
    valid_drafts,
)
from app.utils.port_zones import commercial_tanker_filter
from app.utils.sts_cargo import assess_cargo
from app.utils.sts_geometry import heading_swing_deg

_NEARBY_DEG = 0.01  # About 1.1 km
_MAX_NEARBY_FIXES = 60_000
_MAX_STOPS_SEARCHED = 40
_OWN_PORT_KM = 35.0
_ANY_PORT_KM = 40.0
_CONFIDENCE = {"transfer": 0.7, "possible": 0.4, "supply": 0.3, "moored": 0.1}

@lru_cache(maxsize=1)
def _world_ports() -> tuple:
    return tuple(p for p in load_ports_from_file() if not p.is_anchorage)


def place_name(lat: float, lon: float, ports: list[tuple[str, float, float]]) -> str:
    """Nearest known port, or a coordinate for open water."""
    own = min(((haversine_km(lat, lon, p_lat, p_lon), name) for name, p_lat, p_lon in ports), default=None)
    if own and own[0] <= _OWN_PORT_KM:
        return own[1]
    nearby = (p for p in _world_ports() if abs(p.latitude - lat) < 0.5)
    other = min(((haversine_km(lat, lon, p.latitude, p.longitude), p.name) for p in nearby), default=None)
    if other and other[0] <= _ANY_PORT_KM:
        return other[1]
    return f"Open sea ({lat:.2f}, {lon:.2f})"


async def _nearby_tracks(session: AsyncSession, own: Sequence[int], lat: float, lon: float, start, end) -> dict[int, list]:
    lon_span = _NEARBY_DEG / max(math.cos(math.radians(lat)), 0.2)
    rows = (
        await session.execute(
            select(*TRACK_COLUMNS)
            .where(
                VesselPosition.time.between(start, end),
                VesselPosition.latitude.between(lat - _NEARBY_DEG, lat + _NEARBY_DEG),
                VesselPosition.longitude.between(lon - lon_span, lon + lon_span),
                VesselPosition.mmsi.not_in(own),
            )
            .order_by(VesselPosition.time.asc())
            .limit(_MAX_NEARBY_FIXES)
        )
    ).all()
    tracks: dict[int, list] = {}
    for row in rows:
        tracks.setdefault(row.mmsi, []).append(row)
    return tracks


async def _describe_meeting(
    session, vessel: Vessel, hull: Hull, own_sanction: SanctionMatch | None, track: list, partner: Vessel, other: list, window
) -> dict:
    start, end = window
    change = await draft_change(session, vessel, start, end, hull.mmsis)
    partner_change = await draft_change(session, partner, start, end)
    cargo = assess_cargo(vessel, partner, change, partner_change)
    stored = await find_stored_event(session, hull.mmsis, partner.mmsi, start, end)
    swings = [
        heading_swing_deg(f.heading for f in fixes if start <= f.time <= end) for fixes in (track, other)
    ]
    swing = max((s for s in swings if s is not None), default=None)
    verdict = meeting_verdict(cargo.transfer, swing)
    partner_sanction = await find_hull_sanction(session, partner, await load_hull(session, partner))
    listed = [match for match in (own_sanction, partner_sanction) if match and match.certain]
    boost = settings.STS_SANCTION_CONFIDENCE if listed else 0.0
    moved = verdict in ("transfer", "possible")
    return {
        "partner_mmsi": partner.mmsi,
        "partner_name": partner.name,
        "partner_dwt": sourced_dwt(partner.dwt, partner.dwt_source),
        "partner_sanctioned": bool(partner_sanction and partner_sanction.certain),
        "partner_sanction": partner_sanction,
        "start_time": start,
        "end_time": end,
        "verdict": verdict,
        "cargo_from_mmsi": cargo.from_mmsi if moved else None,
        # The stored event knows when the draft change also covers other meetings
        "estimated_volume_barrels": (stored.estimated_volume_barrels if stored else cargo.barrels) if moved else None,
        "draft_basis": stored.draft_basis if stored else None,
        "draft_change": change,
        "partner_draft_change": partner_change,
        "confidence": round(min(_CONFIDENCE[verdict] + boost, 1.0), 2),
    }


async def _meetings(session: AsyncSession, vessel: Vessel, hull: Hull, track: list, lat: float, lon: float) -> list[dict]:
    """Tankers that lay alongside ``vessel`` during one stop (``track`` is that stop)."""
    tracks = await _nearby_tracks(session, hull.mmsis, lat, lon, track[0].time, track[-1].time)
    if not tracks:
        return []
    partners = (
        await session.execute(
            select(Vessel).where(Vessel.mmsi.in_(tracks), commercial_tanker_filter(Vessel))
        )
    ).scalars().all()
    own_sanction = await find_hull_sanction(session, vessel, hull) if partners else None
    found = []
    for partner in partners:
        same_hull = is_self_sts_pair(
            vessel.mmsi, partner.mmsi, imo_a=vessel.imo, imo_b=partner.imo,
            name_a=vessel.name, name_b=partner.name, length_a=vessel.length, length_b=partner.length,
            dwt_a=vessel.dwt, dwt_b=partner.dwt, flag_a=vessel.flag, flag_b=partner.flag,
        )
        window = None if same_hull else meeting_window(track, tracks[partner.mmsi], vessel, partner)
        if window:
            found.append(
                await _describe_meeting(
                    session, vessel, hull, own_sanction, track, partner, tracks[partner.mmsi], window
                )
            )
    return sorted(found, key=lambda m: m["start_time"])


async def load_port_places(session: AsyncSession) -> list[tuple[str, float, float]]:
    rows = (await session.execute(select(Port.name, Port.latitude, Port.longitude))).all()
    return [(r.name, r.latitude, r.longitude) for r in rows]


def _sail_step(fixes: list, vessel: Vessel, ports: list) -> dict | None:
    leg = sailing_leg(fixes)
    if leg is None:
        return None
    drafts = valid_drafts(fixes, vessel.length)
    draft = median(drafts) if drafts else None  # One update on arrival must not change the whole leg
    return {
        **leg,
        "load": load_state(draft, vessel.length),
        "from_place": place_name(fixes[0].latitude, fixes[0].longitude, ports),
        "to_place": place_name(fixes[-1].latitude, fixes[-1].longitude, ports),
    }


async def build_steps(
    session: AsyncSession, vessel: Vessel, track: list, ports: list, hull: Hull | None = None
) -> list[dict]:
    """``track`` as alternating stops and sailing legs, oldest first.

    With ``hull``, each stop lists the ships met there, which takes a slow search per stop.
    """
    stops = find_stops(track)
    searched = set(stops[-_MAX_STOPS_SEARCHED:]) if hull else set()
    steps: list[dict] = []
    previous_end = 0
    for first, last in stops:
        fixes = track[first : last + 1]
        lat, lon = median(f.latitude for f in fixes), median(f.longitude for f in fixes)
        drafts = valid_drafts(fixes, vessel.length)
        draft_in, draft_out = (drafts[0], drafts[-1]) if drafts else (None, None)
        leg = _sail_step(track[previous_end : first + 1], vessel, ports)
        if leg:
            steps.append(leg)
        steps.append(
            {
                "kind": "stop",
                "start_time": fixes[0].time,
                "end_time": fixes[-1].time,
                "place": place_name(lat, lon, ports),
                "lat": round(lat, 4),
                "lon": round(lon, 4),
                "draft_in": draft_in,
                "draft_out": draft_out,
                "load": load_state(draft_out, vessel.length),
                "encounters": await _meetings(session, vessel, hull, fixes, lat, lon) if (first, last) in searched else [],
            }
        )
        previous_end = last
    leg = _sail_step(track[previous_end:], vessel, ports)
    if leg:
        steps.append(leg)
    return steps


async def build_journey(session: AsyncSession, vessel: Vessel, days: int) -> dict:
    """The vessel's last ``days`` as alternating stops and sailing legs."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    hull = await load_hull(session, vessel)
    track = await load_track(session, hull.mmsis, since, now)
    ports = await load_port_places(session)
    sanction = await find_hull_sanction(session, vessel, hull)
    steps = await build_steps(session, vessel, track, ports, hull)
    await add_passages(session, steps, track, hull.mmsis, since)
    return {
        "mmsi": vessel.mmsi,
        "name": vessel.name,
        "destination": hull.current.destination,
        "sanctioned": bool(sanction and sanction.certain),
        "sanction": sanction,
        "days": days,
        "other_identities": [asdict(identity) for identity in hull.others],
        "steps": steps,
    }
