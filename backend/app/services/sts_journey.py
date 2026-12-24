"""Join both tankers of one STS event into a single story: source, transfer, destination."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Port, PortCall, STSEvent, UnlocodePort, Vessel, VesselSchedule
from app.services.journey_analysis import build_steps, load_port_places, load_track, place_name
from app.services.sts_evidence import any_sanctioned
from app.services.sts_partners import load_ship_meetings
from app.types.sts import CargoAssessment
from app.utils.ais_destination import is_port_like, readable_destination
from app.utils.cargo import estimate_cargo_on_board
from app.utils.geo import haversine_km
from app.utils.journey import load_state, meeting_window, valid_drafts
from app.utils.sts_cargo import assess_cargo
from app.utils.sts_flow import assess_flow

_PAIR_SEARCH = timedelta(hours=72)  # The live detector often records only part of a long meeting
_PORT_CALL_LOOKBACK = timedelta(days=90)
_DECLARED_MAX_AGE = timedelta(days=30)  # Later, the AIS destination belongs to another voyage
_DRAFT_EDGE = timedelta(hours=1)
_SAME_AREA_KM = 50.0  # Stops this close to the transfer say nothing about where a ship came from
_STATIC_DRAFT_M = 0.1


def _between(track: Sequence, start: datetime, end: datetime) -> list:
    return [fix for fix in track if start <= fix.time <= end]


def full_meeting(event: STSEvent, end: datetime, tracks: Sequence, vessels: Sequence) -> tuple[datetime, datetime]:
    """The recorded event, widened to the whole time the stored tracks lay side by side."""
    start = event.start_time
    nearby = [_between(track, start - _PAIR_SEARCH, end + _PAIR_SEARCH) for track in tracks]
    window = meeting_window(*nearby, *vessels)
    if window is None or window[1] < start or window[0] > end:
        return start, end
    return min(start, window[0]), max(end, window[1])


def _meeting_place(event: STSEvent, tracks: Sequence, window: tuple) -> Optional[tuple[float, float]]:
    """Where the event was recorded, or for old rows without a position, where the ships lay."""
    if event.lat is not None and event.lon is not None:
        return event.lat, event.lon
    fix = next((f for track in tracks for f in _between(track, *window)), None)
    return (fix.latitude, fix.longitude) if fix else None


def drafts_around(track: Sequence, vessel: Vessel, start: datetime, end: datetime) -> tuple[Optional[float], Optional[float]]:
    """Last draft reported before the meeting and the newest one soon after it."""
    lead = timedelta(hours=settings.STS_DRAFT_LOOKBACK_HOURS)
    lag = timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    before = valid_drafts(_between(track, start - lead, start + _DRAFT_EDGE), vessel.length)
    after = valid_drafts(_between(track, end - _DRAFT_EDGE, end + lag), vessel.length)
    return (before[-1] if before else None, after[-1] if after else None)


def _event_cargo(event: STSEvent, vessels: Sequence, drafts: Sequence) -> CargoAssessment:
    """What the detector stored, or a fresh assessment for events older than that feature."""
    if event.cargo_transfer:
        return CargoAssessment(event.cargo_transfer, event.cargo_from_mmsi, event.estimated_volume_barrels)
    changes = [
        round(after - before, 2) if before is not None and after is not None else stored
        for (before, after), stored in zip(drafts, (event.vessel_a_draft_change, event.vessel_b_draft_change))
    ]
    return assess_cargo(*vessels, *changes)


async def _cargo_calls(session: AsyncSession, mmsi: int, since: datetime) -> list:
    """Port calls that loaded or unloaded oil, oldest first."""
    return list(
        (
            await session.execute(
                select(PortCall.arrival_time, PortCall.departure_time, PortCall.outcome, Port.name)
                .join(Port, Port.id == PortCall.port_id)
                .where(
                    PortCall.mmsi == mmsi,
                    PortCall.departure_time >= since,
                    PortCall.outcome.in_(("loading", "unloading")),
                )
                .order_by(PortCall.departure_time.asc())
            )
        ).all()
    )


def _is_near(lat: float, lon: float, place: Optional[tuple[float, float]]) -> bool:
    return place is not None and haversine_km(lat, lon, *place) <= _SAME_AREA_KM


def _stops_elsewhere(steps: Sequence[dict], place: Optional[tuple[float, float]]) -> list[dict]:
    return [s for s in steps if s["kind"] == "stop" and not _is_near(s["lat"], s["lon"], place)]


def find_source(
    calls: Sequence, steps: Sequence[dict], track: Sequence, place: Optional[tuple[float, float]],
    place_label: Optional[str], start: datetime,
) -> Optional[dict]:
    """Where the ship came from: its loading port when recorded, else its last stop in another area.

    ``track`` is the ship's track before the transfer and ``place`` where the transfer happened.
    """
    earlier = [call for call in calls if call.departure_time <= start]
    if earlier and earlier[-1].outcome == "loading":
        return {"basis": "loaded", "place": earlier[-1].name, "time": earlier[-1].departure_time}
    stops = _stops_elsewhere(steps, place)
    if stops:
        return {"basis": "departed", "place": stops[-1]["place"], "time": stops[-1]["end_time"]}
    if not track:
        return None
    first = track[0]
    if _is_near(first.latitude, first.longitude, place):
        return {"basis": "local", "place": place_label, "time": first.time} if place_label else None
    origin = steps[0].get("from_place") or steps[0]["place"] if steps else None
    return {"basis": "first_seen", "place": origin, "time": first.time} if origin else None


def _declared(vessel: Vessel, schedule, now: datetime) -> Optional[dict]:
    raw = readable_destination(schedule.raw_destination if schedule else vessel.destination)
    port = schedule.port_name if schedule else None
    if port is None and raw and not is_port_like(raw):
        return {"basis": "reports", "place": raw}
    place = port or raw
    if not place:
        return None
    if schedule and schedule.schedule_status == "arrived":
        return {"basis": "arrived", "place": place}
    etas = (schedule.reported_eta, schedule.calculated_eta) if schedule else (vessel.eta,)
    return {
        "basis": "declared",
        "place": place,
        "time": next((eta for eta in etas if eta and eta > now), None),
        "remaining_nm": schedule.remaining_distance_nm if schedule else None,
    }


def find_destination(
    calls: Sequence, steps: Sequence[dict], place: Optional[tuple[float, float]], end: datetime, now: datetime,
    vessel: Vessel, schedule,
) -> Optional[dict]:
    """Where the ship went: a recorded unloading, else its AIS destination, else its next stop elsewhere."""
    later = [call for call in calls if call.arrival_time >= end]
    if later and later[0].outcome == "unloading":
        return {"basis": "unloaded", "place": later[0].name, "time": later[0].arrival_time}
    if not later and now - end <= _DECLARED_MAX_AGE:
        declared = _declared(vessel, schedule, now)
        if declared:
            return declared
    stop = next(iter(_stops_elsewhere(steps, place)), None)
    return {"basis": "next_stop", "place": stop["place"], "time": stop["start_time"]} if stop else None


async def _load_schedule(session: AsyncSession, mmsi: int):
    return (
        await session.execute(
            select(
                VesselSchedule.raw_destination,
                VesselSchedule.reported_eta,
                VesselSchedule.calculated_eta,
                VesselSchedule.remaining_distance_nm,
                VesselSchedule.schedule_status,
                UnlocodePort.name.label("port_name"),
            )
            .outerjoin(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
            .where(VesselSchedule.mmsi == mmsi)
        )
    ).first()


def is_draft_static(track: Sequence, vessel: Vessel) -> bool:
    """One unchanged draft through the whole period: the crew probably never updates it."""
    drafts = valid_drafts(track, vessel.length)
    return bool(drafts) and max(drafts) - min(drafts) <= _STATIC_DRAFT_M


def _cargo_level(vessel: Vessel, draft: Optional[float], when: str, static: bool) -> dict:
    """What a draft says about the cargo on board; a draft that never moves says nothing."""
    if static:
        return {f"draft_{when}": draft}
    cargo = estimate_cargo_on_board(
        draft, min_draft=vessel.min_draft, max_draft=vessel.max_draft,
        length_m=vessel.length, beam_m=vessel.beam, dwt=vessel.dwt,
    )
    return {
        f"draft_{when}": draft,
        f"load_{when}": load_state(draft, vessel.length),
        f"fill_{when}": cargo.fill_fraction if cargo else None,
        f"barrels_{when}": cargo.barrels if cargo else None,
    }


async def _describe_ship(
    session: AsyncSession, vessel: Vessel, track: list, drafts: tuple, window: tuple, place: Optional[tuple],
    place_label: Optional[str], ports: list, from_mmsi: Optional[int], now: datetime,
) -> dict:
    start, end = window
    inbound = [f for f in track if f.time <= start]
    before = await build_steps(session, vessel, inbound, ports)
    after = await build_steps(session, vessel, [f for f in track if f.time >= end], ports)
    calls = await _cargo_calls(session, vessel.mmsi, start - _PORT_CALL_LOOKBACK)
    schedule = await _load_schedule(session, vessel.mmsi)
    static = is_draft_static(track, vessel)
    if static:
        for step in (*before, *after):
            step["load"] = "unknown"
    return {
        "mmsi": vessel.mmsi,
        "name": vessel.name,
        "flag": vessel.flag,
        "dwt": vessel.dwt,
        "sanctioned": await any_sanctioned(session, (vessel,)),
        "role": None if from_mmsi is None else "giver" if from_mmsi == vessel.mmsi else "receiver",
        "source": find_source(calls, before, inbound, place, place_label, start),
        "destination": find_destination(calls, after, place, end, now, vessel, schedule),
        "draft_static": static,
        **_cargo_level(vessel, drafts[0], "before", static),
        **_cargo_level(vessel, drafts[1], "after", static),
        "steps_before": before,
        "steps_after": after,
    }


async def build_sts_journey(session: AsyncSession, event: STSEvent, days: int) -> dict:
    """Both ships from ``days`` before the transfer to ``days`` after it (or now)."""
    now = datetime.now(timezone.utc)
    recorded_end = event.end_time or now
    since = event.start_time - timedelta(days=days)
    until = min(now, recorded_end + timedelta(days=days))
    vessels = [await session.get(Vessel, mmsi) for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi)]
    tracks = [await load_track(session, v.mmsi, since, until) for v in vessels]
    ports = await load_port_places(session)
    window = full_meeting(event, recorded_end, tracks, vessels)
    drafts = [drafts_around(track, v, *window) for track, v in zip(tracks, vessels)]
    cargo = _event_cargo(event, vessels, drafts)
    flow = assess_flow(*await load_ship_meetings(session, vessels), cargo)
    place = _meeting_place(event, tracks, window)
    place_label = place_name(*place, ports) if place else None
    return {
        "event_id": event.id,
        "days": days,
        "meeting": {
            "start_time": window[0],
            "end_time": window[1],
            "ongoing": event.end_time is None,
            "place": place_label,
            "flow": asdict(flow),
            "estimated_volume_barrels": cargo.barrels if flow.from_mmsi == cargo.from_mmsi else None,
            "confidence": event.confidence,
        },
        "ships": [
            await _describe_ship(session, v, track, draft, window, place, place_label, ports, flow.from_mmsi, now)
            for v, track, draft in zip(vessels, tracks, drafts)
        ],
    }
