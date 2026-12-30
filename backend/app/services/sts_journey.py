"""Join both tankers of one STS event into a single story: source, transfer, destination."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Port, PortCall, UnlocodePort, Vessel, VesselSchedule
from app.schemas import STSEventResponse
from app.services.ais_tracks import load_track
from app.services.hull_identity import load_hull
from app.services.journey_analysis import build_steps, load_port_places, place_name
from app.services.sts_classification import classify_events
from app.services.sanctions import find_hull_sanction
from app.services.sanctions_lists import load_list_ages
from app.types.hull import Hull
from app.types.sts import CargoAssessment
from app.utils.ais_destination import is_port_like, readable_destination
from app.utils.cargo import sourced_dwt
from app.utils.geo import haversine_km
from app.utils.journey import between, drafts_around, full_meeting, load_state
from app.utils.separation import find_silence, separation_series
from app.utils.sts_cargo import assess_cargo

_PORT_CALL_LOOKBACK = timedelta(days=90)
_UNLOADING_MAX_WAIT = timedelta(days=60)  # Later, it belongs to another voyage
_DECLARED_MAX_AGE = timedelta(days=30)
_DECLARED_AFTER_STOP_MAX_AGE = timedelta(days=7)  # The AIS destination is today's, so a ship that stopped may be on a new voyage
_SAME_AREA_KM = 50.0  # Stops this close to the transfer say nothing about where a ship came from


def _meeting_place(event: STSEventResponse, tracks: Sequence, window: tuple) -> Optional[tuple[float, float]]:
    """Where the event was recorded, or for old rows without a position, where the ships lay."""
    if event.lat is not None and event.lon is not None:
        return event.lat, event.lon
    fix = next((f for track in tracks for f in between(track, *window)), None)
    return (fix.latitude, fix.longitude) if fix else None


def _event_cargo(event: STSEventResponse, vessels: Sequence, drafts: Sequence) -> CargoAssessment:
    """What the detector stored, or a fresh assessment for events older than that feature."""
    if event.cargo_transfer:
        return CargoAssessment(event.cargo_transfer, event.cargo_from_mmsi, event.estimated_volume_barrels)
    changes = [
        round(after - before, 2) if before is not None and after is not None else stored
        for (before, after), stored in zip(drafts, (event.vessel_a_draft_change, event.vessel_b_draft_change))
    ]
    return assess_cargo(*vessels, *changes)


async def _cargo_calls(session: AsyncSession, mmsis: Sequence[int], since: datetime) -> list:
    """Port calls that loaded or unloaded oil, oldest first."""
    return list(
        (
            await session.execute(
                select(PortCall.arrival_time, PortCall.departure_time, PortCall.outcome, Port.name)
                .join(Port, Port.id == PortCall.port_id)
                .where(
                    PortCall.mmsi.in_(mmsis),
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
    place_label: Optional[str], start: datetime, load: str = "unknown",
) -> Optional[dict]:
    """Where the ship came from: its loading port when recorded, else its last stop in another area.

    ``track`` is the ship's track before the transfer and ``place`` where the transfer happened.
    ``load`` is its state on arrival: an empty ship did not bring oil from its last loading port.
    """
    earlier = [call for call in calls if call.departure_time <= start]
    if earlier and earlier[-1].outcome == "loading" and load != "empty":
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


def _declared(vessel: Vessel, schedule, now: datetime, place_label: Optional[str]) -> Optional[dict]:
    raw = readable_destination(schedule.raw_destination if schedule else vessel.destination)
    port = schedule.port_name if schedule else None
    if port is None and raw and not is_port_like(raw):
        return {"basis": "reports", "place": raw}
    place = port or raw
    if not place or place == place_label:  # Still naming the port where the transfer was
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
    vessel: Vessel, schedule, place_label: Optional[str] = None,
) -> Optional[dict]:
    """Where the ship went: a recorded unloading, else its AIS destination, else its next stop elsewhere."""
    later = [call for call in calls if end <= call.arrival_time <= end + _UNLOADING_MAX_WAIT]
    stop = next(iter(_stops_elsewhere(steps, place)), None)
    declared_max_age = _DECLARED_AFTER_STOP_MAX_AGE if stop else _DECLARED_MAX_AGE
    if later and later[0].outcome == "unloading":
        return {"basis": "unloaded", "place": later[0].name, "time": later[0].arrival_time}
    if not later and now - end <= declared_max_age:
        declared = _declared(vessel, schedule, now, place_label)
        if declared:
            return declared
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


async def _describe_ship(
    session: AsyncSession, vessel: Vessel, hull: Hull, track: list, window: tuple, place: Optional[tuple],
    place_label: Optional[str], ports: list, from_mmsi: Optional[int], now: datetime,
    draft_before: Optional[float],
) -> dict:
    start, end = window
    inbound = [f for f in track if f.time <= start]
    before = await build_steps(session, vessel, inbound, ports)
    after = await build_steps(session, vessel, [f for f in track if f.time >= end], ports)
    calls = await _cargo_calls(session, hull.mmsis, start - _PORT_CALL_LOOKBACK)
    schedule = await _load_schedule(session, hull.current.mmsi)
    sanction = await find_hull_sanction(session, vessel, hull)
    return {
        "mmsi": vessel.mmsi,
        "name": vessel.name,
        "flag": vessel.flag,
        "dwt": sourced_dwt(vessel.dwt, vessel.dwt_source),
        "imo": hull.imo,
        "sanctions_program": sanction.program if sanction and sanction.certain else None,
        "sanction": sanction,
        "role": None if from_mmsi is None else "giver" if from_mmsi == vessel.mmsi else "receiver",
        "source": find_source(calls, before, inbound, place, place_label, start, load_state(draft_before, vessel.length)),
        "destination": find_destination(calls, after, place, end, now, hull.current, schedule, place_label),
        "stops": [step for step in (*before, *after) if step["kind"] == "stop"],
        "other_identities": [asdict(identity) for identity in hull.others],
    }


async def build_sts_journey(session: AsyncSession, event: STSEventResponse, days: int) -> dict:
    """Both ships from ``days`` before the transfer to ``days`` after it (or now)."""
    now = datetime.now(timezone.utc)
    recorded_end = event.end_time or now
    since = event.start_time - timedelta(days=days)
    until = min(now, recorded_end + timedelta(days=days))
    vessels = [await session.get(Vessel, mmsi) for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi)]
    hulls = [await load_hull(session, vessel) for vessel in vessels]
    tracks = [await load_track(session, hull.mmsis, since, until) for hull in hulls]
    ports = await load_port_places(session)
    window = full_meeting(event.start_time, recorded_end, tracks, vessels)
    drafts = [drafts_around(track, v.length, *window) for track, v in zip(tracks, vessels)]
    cargo = _event_cargo(event, vessels, drafts)
    [flow] = await classify_events(session, [event], [cargo])
    place = _meeting_place(event, tracks, window)
    place_label = place_name(*place, ports) if place else None
    silence = find_silence(*tracks)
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
            "recordings": event.meetings,
            "draft_basis": event.draft_basis,
            "draft_shared_mmsi": event.draft_shared_mmsi,
        },
        "ships": [
            await _describe_ship(session, v, hull, track, window, place, place_label, ports, flow.from_mmsi, now, draft_before)
            for v, hull, track, (draft_before, _) in zip(vessels, hulls, tracks, drafts)
        ],
        "sanctions_lists": await load_list_ages(session),
        "separation": separation_series(*tracks, window),
        "silence": {
            "mmsi": vessels[silence.ship].mmsi,
            "since": silence.since,
            "assumed_until": silence.assumed_until,
        } if silence else None,
    }
