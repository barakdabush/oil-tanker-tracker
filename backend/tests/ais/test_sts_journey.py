"""One story for both ships of an STS event: source, transfer window, destination."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas import SanctionMatch
from app.schemas.journey import STSJourneyResponse
from app.services import sts_journey
from app.types.hull import Hull, ShipId
from app.types.sts import ShipMeetings
from app.utils.sts_flow import assess_flow

START = datetime(2026, 12, 15, tzinfo=timezone.utc)
END = START + timedelta(hours=10)
NOW = END + timedelta(days=3)


def _fix(hour, lat=2.16, lon=102.18, *, speed=0.0, draft=None, mmsi=1):
    return SimpleNamespace(
        mmsi=mmsi, time=START + timedelta(hours=hour), latitude=lat, longitude=lon,
        speed=speed, heading=float(hour * 12 % 360), draft=draft,
    )


def _ship(mmsi, name, **extra):
    return SimpleNamespace(**{
        "mmsi": mmsi, "name": name, "imo": None, "length": 333.0, "beam": 60.0, "dwt": 300_000.0, "dwt_source": "registry", "flag": None,
        "destination": "CN NGB", "eta": None, "min_draft": None, "max_draft": None, **extra,
    })


def _event(**extra):
    return SimpleNamespace(**{
        "id": uuid.uuid4(), "vessel_a_mmsi": 1, "vessel_b_mmsi": 2, "start_time": START + timedelta(hours=4),
        "end_time": START + timedelta(hours=5), "lat": 2.16, "lon": 102.18, "confidence": 0.8, "status": "confirmed",
        "cargo_transfer": None, "cargo_from_mmsi": None, "meetings": [], "draft_basis": None, "draft_shared_mmsi": None, "estimated_volume_barrels": None,
        "vessel_a_draft_change": None, "vessel_b_draft_change": None, **extra,
    })


def _voyage(mmsi, draft_before, draft_after):
    """Sails in for a day, lies alongside for 10 h, then sails out."""
    inbound = [_fix(-24 + i, 2.16 - 0.15 * (24 - i), speed=9.0, draft=draft_before, mmsi=mmsi) for i in range(24)]
    alongside = [_fix(i * 0.5, draft=draft_before if i < 10 else draft_after, mmsi=mmsi) for i in range(21)]
    outbound = [_fix(11 + i, 2.16 + 0.15 * (i + 1), speed=9.0, draft=draft_after, mmsi=mmsi) for i in range(24)]
    return inbound + alongside + outbound


def _call(outcome, name, arrival, departure):
    return SimpleNamespace(outcome=outcome, name=name, arrival_time=arrival, departure_time=departure)


MELAKA, FAR = (2.16, 102.18), (25.0, 56.0)


def _stop(place, start, end, at=FAR):
    return {"kind": "stop", "place": place, "start_time": start, "end_time": end, "lat": at[0], "lon": at[1]}


def _sail(start, end, origin="Open sea"):
    return {"kind": "sail", "from_place": origin, "start_time": start, "end_time": end}


def _source(calls, steps, track=()):
    return sts_journey.find_source(calls, steps, track, MELAKA, "Melaka", START)


def test_source_prefers_the_recorded_loading_port():
    loaded = _call("loading", "Ras Tanura", START - timedelta(days=9), START - timedelta(days=8))
    steps = [_stop("Fujairah", START - timedelta(days=6), START - timedelta(days=5)), _sail(START - timedelta(days=5), START)]
    assert _source([loaded], steps)["place"] == "Ras Tanura"

    emptied = _call("unloading", "Ningbo", START - timedelta(days=7), START - timedelta(days=6))
    source = _source([loaded, emptied], steps)
    assert (source["basis"], source["place"]) == ("departed", "Fujairah")


def test_source_looks_past_stops_near_the_meeting_point():
    nearby = _stop("Melaka", START - timedelta(days=1), START, at=(2.3, 102.0))
    sailed_in = [_sail(START - timedelta(days=5), START - timedelta(days=1), "Suez"), nearby]
    source = _source([], sailed_in, [_fix(-120, 29.9, 32.5)])
    assert (source["basis"], source["place"]) == ("first_seen", "Suez")

    fujairah = _stop("Fujairah", START - timedelta(days=6), START - timedelta(days=5))
    assert _source([], [fujairah, nearby, nearby])["place"] == "Fujairah"

    assert _source([], [nearby], [_fix(-24)])["basis"] == "local"


def test_empty_ship_did_not_come_with_oil_from_its_last_loading_port():
    loaded = _call("loading", "Ras Tanura", START - timedelta(days=60), START - timedelta(days=59))
    steps = [_stop("Fujairah", START - timedelta(days=6), START - timedelta(days=5))]
    source = sts_journey.find_source([loaded], steps, (), MELAKA, "Melaka", START, "empty")
    assert (source["basis"], source["place"]) == ("departed", "Fujairah")


def _schedule(**extra):
    return SimpleNamespace(**{
        "raw_destination": "CNNGB", "port_name": "Ningbo", "schedule_status": "on_time", "remaining_distance_nm": 900.0,
        "reported_eta": NOW - timedelta(days=30), "calculated_eta": NOW + timedelta(days=4), **extra,
    })


def test_destination_ignores_a_stale_eta():
    destination = sts_journey.find_destination([], [], MELAKA, END, NOW, _ship(1, "A"), _schedule())
    assert (destination["basis"], destination["place"]) == ("declared", "Ningbo")
    assert destination["time"] == NOW + timedelta(days=4)


def test_destination_prefers_recorded_unloading_and_drops_old_declarations():
    unloaded = _call("unloading", "Zhoushan", END + timedelta(days=2), END + timedelta(days=3))
    assert sts_journey.find_destination([unloaded], [], MELAKA, END, NOW, _ship(1, "A"), _schedule())["place"] == "Zhoushan"

    steps = [_stop("Melaka", END, END + timedelta(hours=9), at=MELAKA), _stop("Singapore", END + timedelta(days=1), END + timedelta(days=2))]
    much_later = END + timedelta(days=60)
    destination = sts_journey.find_destination([], steps, MELAKA, END, much_later, _ship(1, "A"), _schedule())
    assert (destination["basis"], destination["place"]) == ("next_stop", "Singapore")


def _destination(calls=(), steps=(), now=NOW):
    return sts_journey.find_destination(calls, steps, MELAKA, END, now, _ship(1, "A"), _schedule(), "Ningbo Anchorage")


def test_destination_ignores_later_voyages():
    months_later = _call("unloading", "Zhoushan", END + timedelta(days=61), END + timedelta(days=62))
    assert _destination([months_later])["basis"] == "declared"

    steps = [_stop("Singapore", END + timedelta(days=1), END + timedelta(days=2))]
    assert _destination(steps=steps)["place"] == "Ningbo"
    assert _destination(steps=steps, now=END + timedelta(days=8))["place"] == "Singapore"


def test_destination_is_not_the_port_of_the_meeting():
    args = ([], [], MELAKA, END, NOW, _ship(1, "A"), _schedule())
    assert sts_journey.find_destination(*args, "Ningbo") is None


def test_destination_text_that_is_no_port_is_not_shown_as_one():
    def declared(raw):
        return sts_journey.find_destination([], [], MELAKA, END, NOW, _ship(1, "A", destination=raw), None)

    assert declared("@@@@@@@@@@@@@@@@@@@2") is None
    assert declared("0MU#6") is None
    assert declared("FOR ORDERS") == {"basis": "reports", "place": "FOR ORDERS"}
    assert declared("CEUTA")["basis"] == "declared"


LISTED = SanctionMatch(listed_by="US", certain=True, program="IRAN-EO13902", listed_name="GIVER", matched_on="mmsi", matched_number=1)


async def _build(monkeypatch, tracks):
    ships = {1: _ship(1, "GIVER"), 2: _ship(2, "RECEIVER")}
    monkeypatch.setattr(sts_journey, "load_track", AsyncMock(side_effect=lambda _s, mmsis, *_: tracks[mmsis[0]]))
    monkeypatch.setattr(sts_journey, "load_port_places", AsyncMock(return_value=[("Melaka", 2.16, 102.18)]))
    monkeypatch.setattr(sts_journey, "_cargo_calls", AsyncMock(return_value=[]))
    monkeypatch.setattr(sts_journey, "_load_schedule", AsyncMock(return_value=None))
    classify = AsyncMock(side_effect=lambda _s, _events, cargoes: [
        assess_flow(*(ShipMeetings(mmsi, ship.name, ship.dwt) for mmsi, ship in ships.items()), cargoes[0])
    ])
    monkeypatch.setattr(sts_journey, "classify_events", classify)
    monkeypatch.setattr(sts_journey, "find_hull_sanction", AsyncMock(side_effect=lambda _s, v, _h: LISTED if v.mmsi == 1 else None))
    monkeypatch.setattr(sts_journey, "load_hull", AsyncMock(side_effect=lambda _s, v: Hull((ShipId(v.mmsi, None),), v)))
    monkeypatch.setattr(sts_journey, "load_list_ages", AsyncMock(return_value=[]))
    session = MagicMock()
    session.get = AsyncMock(side_effect=lambda _model, mmsi: ships[mmsi])

    return STSJourneyResponse(**await sts_journey.build_sts_journey(session, _event(), 14))


@pytest.mark.asyncio
async def test_ship_that_fell_silent_is_named(monkeypatch):
    receiver = [f for f in _voyage(2, 11.0, 20.0) if f.time <= END]
    journey = await _build(monkeypatch, {1: _voyage(1, 21.0, 11.0), 2: receiver})
    assert (journey.silence.mmsi, journey.silence.since) == (2, END)
    assert journey.separation[-1].time == journey.silence.assumed_until > END
    assert journey.separation[-1].estimated and journey.separation[-1].distance_nm > 5


@pytest.mark.asyncio
async def test_both_ships_are_split_around_one_transfer(monkeypatch):
    journey = await _build(monkeypatch, {1: _voyage(1, 21.0, 11.0), 2: _voyage(2, 11.0, 20.0)})
    assert journey.silence is None

    # The one-hour event is widened to the ten hours the ships really lay together.
    assert (journey.meeting.start_time, journey.meeting.end_time) == (START, END)
    assert (journey.meeting.place, journey.meeting.flow.kind, journey.meeting.flow.from_mmsi) == ("Melaka", "cargo", 1)
    giver, receiver = journey.ships
    assert (giver.role, receiver.role) == ("giver", "receiver")
    assert (giver.source.basis, giver.stops) == ("first_seen", [])
    during = [p.distance_nm for p in journey.separation if START <= p.time <= END]
    assert during and max(during) == 0
    assert (giver.sanctions_program, receiver.sanctions_program) == ("IRAN-EO13902", None)
