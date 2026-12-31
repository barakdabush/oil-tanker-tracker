"""On-demand journey analysis: stops, legs, meetings and verdicts."""

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.journey import VesselJourneyResponse
from app.services import journey_analysis
from app.types.hull import Hull, ShipId
from app.utils.journey import find_stops, load_state, meeting_verdict, meeting_window, sailing_leg

START = datetime(2026, 12, 15, tzinfo=timezone.utc)


def _fix(hour, lat, lon, *, speed=0.0, heading=0.0, draft=None, mmsi=1):
    return SimpleNamespace(
        mmsi=mmsi, time=START + timedelta(hours=hour), latitude=lat, longitude=lon,
        speed=speed, heading=heading, draft=draft,
    )


def _vlcc(mmsi, name):
    return SimpleNamespace(
        mmsi=mmsi, name=name, imo=None, length=333.0, beam=60.0, dwt=300_000.0, dwt_source="registry", flag=None, destination="JP KII"
    )


def _voyage(mmsi=1, east_m=0.0, draft_in=11.0, draft_out=20.0):
    """Anchored 10 h swinging with the tide, then sails 100+ nm."""
    lon_offset = east_m / (111_320.0 * math.cos(math.radians(2.16)))
    anchored = []
    for step in range(21):
        heading = (step * 12.0) % 360.0
        # keep the partner abeam of ship 1 as both swing together
        bearing = math.radians(heading + 90.0)
        north = math.cos(bearing) * east_m / 111_320.0
        east = math.sin(bearing) * (lon_offset if east_m else 0.0)
        anchored.append(
            _fix(step * 0.5, 2.16 + north, 102.18 + east, heading=heading,
                 draft=draft_in if step < 10 else draft_out, mmsi=mmsi)
        )
    moving = [_fix(11 + i, 2.16 - 0.2 * i, 102.18 + 0.2 * i, speed=11.0, draft=draft_out, mmsi=mmsi) for i in range(1, 9)]
    return anchored + moving


def test_track_splits_into_a_stop_and_a_leg():
    track = _voyage()
    [(first, last)] = find_stops(track)
    assert (first, last) == (0, 20)
    leg = sailing_leg(track[last:])
    assert leg["distance_nm"] > 100
    assert sailing_leg(track[:3]) is None


def test_load_state_follows_hull_size():
    assert load_state(20.0, 333.0) == "loaded"
    assert load_state(11.0, 333.0) == "empty"
    assert load_state(None, 333.0) == "unknown"


def test_meeting_needs_hours_side_by_side():
    a, b = _voyage(1)[:21], _voyage(2, east_m=70.0)[:21]
    assert meeting_window(a, b, _vlcc(1, "A"), _vlcc(2, "B")) == (a[0].time, a[-1].time)
    assert meeting_window(a[:4], b[:4], _vlcc(1, "A"), _vlcc(2, "B")) is None
    far = _voyage(2, east_m=600.0)[:21]
    assert meeting_window(a, far, _vlcc(1, "A"), _vlcc(2, "B")) is None


@pytest.mark.parametrize(
    "cargo, swing, verdict",
    [
        ("confirmed", 300.0, "transfer"),
        ("confirmed", 1.0, "moored"),
        ("confirmed", None, "possible"),
        ("unknown", 90.0, "possible"),
        ("unlikely", 90.0, "supply"),
    ],
)
def test_verdict(cargo, swing, verdict):
    assert meeting_verdict(cargo, swing) == verdict


@pytest.mark.asyncio
async def test_build_journey_tells_the_story(monkeypatch):
    vessel, partner = _vlcc(1, "RECEIVER"), _vlcc(2, "GIVER")
    track = _voyage(1)
    other = _voyage(2, east_m=70.0, draft_in=21.0, draft_out=11.0)

    monkeypatch.setattr(journey_analysis, "load_track", AsyncMock(return_value=track))
    monkeypatch.setattr(journey_analysis, "_nearby_tracks", AsyncMock(return_value={2: other[:21]}))
    monkeypatch.setattr(
        journey_analysis, "draft_change", AsyncMock(side_effect=lambda _s, v, *_: 9.0 if v.mmsi == 1 else -10.0)
    )
    monkeypatch.setattr(journey_analysis, "find_stored_event", AsyncMock(return_value=None))
    monkeypatch.setattr(journey_analysis, "add_passages", AsyncMock())
    monkeypatch.setattr(journey_analysis, "find_hull_sanction", AsyncMock(return_value=None))
    monkeypatch.setattr(journey_analysis, "load_hull", AsyncMock(side_effect=lambda _s, v: Hull((ShipId(v.mmsi, None),), v)))
    ports = MagicMock()
    ports.all.return_value = [SimpleNamespace(name="Melaka anchorage", latitude=2.17, longitude=102.19)]
    partners = MagicMock()
    partners.scalars.return_value.all.return_value = [partner]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[ports, partners])

    journey = VesselJourneyResponse(**await journey_analysis.build_journey(session, vessel, 14))

    stop, leg = journey.steps
    assert (stop.kind, stop.place, stop.load) == ("stop", "Melaka anchorage", "loaded")
    assert leg.kind == "sail"
    [meeting] = stop.encounters
    assert (meeting.verdict, meeting.cargo_from_mmsi, meeting.partner_name) == ("transfer", 2, "GIVER")


def test_meeting_survives_lagging_headings():
    a, b = _voyage(1)[:21], _voyage(2, east_m=70.0)[:21]
    for index, fix in enumerate(b):
        if index % 2:
            fix.heading = (fix.heading + 40.0) % 360.0

    assert meeting_window(a, b, _vlcc(1, "A"), _vlcc(2, "B")) == (a[0].time, a[-1].time)
