"""Unit tests for the area vessel movement replay service and endpoint."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.api.vessels import get_area_vessel_replay
from app.services.vessel_replay import (
    MAX_REPLAY_HOURS,
    fetch_area_vessel_replay,
    validate_replay_bbox,
)


def _rows_res(rows: list):
    res = MagicMock()
    res.all.return_value = rows
    res.scalars.return_value.all.return_value = rows
    return res


def test_validate_replay_bbox_rejects_oversized_and_invalid_bounds():
    # Valid Hormuz viewport
    assert validate_replay_bbox(22.0, 54.0, 27.5, 60.5) == (22.0, 54.0, 27.5, 60.5)

    # Antimeridian wrap (175°E to 175°W => 10° span) is allowed
    assert validate_replay_bbox(-10.0, 175.0, 10.0, -175.0) == (-10.0, 175.0, 10.0, -175.0)

    # Inverted latitudes rejected
    with pytest.raises(ValueError, match="lat_min must be strictly less"):
        validate_replay_bbox(28.0, 54.0, 22.0, 60.5)

    # Whole-world viewport rejected with helpful zoom-in message
    with pytest.raises(ValueError, match="zoom in"):
        validate_replay_bbox(-40.0, -100.0, 50.0, 100.0)

    # Leaflet wrapped span >= 360° rejected
    with pytest.raises(ValueError, match="zoom in"):
        validate_replay_bbox(0.0, -200.0, 30.0, 200.0)


@pytest.mark.asyncio
async def test_fetch_area_vessel_replay_despikes_trims_and_flags_sanctions():
    start = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    # Vessel 1: Moving tanker with a boundary point 1h before start, a GPS teleport spike, and a point after end
    v1_rows = [
        SimpleNamespace(
            mmsi=422000102, time=start - timedelta(hours=1),
            latitude=25.50, longitude=56.00, speed=10.0, course=90.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        SimpleNamespace(
            mmsi=422000102, time=start + timedelta(hours=2),
            latitude=25.55, longitude=56.35, speed=11.2, course=88.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        # Teleport spike (600+ km in 10 minutes) — must be stripped by despike_positions
        SimpleNamespace(
            mmsi=422000102, time=start + timedelta(hours=2, minutes=10),
            latitude=31.00, longitude=56.35, speed=11.2, course=88.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        SimpleNamespace(
            mmsi=422000102, time=start + timedelta(hours=5),
            latitude=25.60, longitude=56.80, speed=10.8, course=85.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        # Boundary point 1h after end (hours=6) -> kept as single trailing anchor
        SimpleNamespace(
            mmsi=422000102, time=start + timedelta(hours=7),
            latitude=25.62, longitude=57.00, speed=10.5, course=85.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        # Extra point 1.5h after end -> trimmed out
        SimpleNamespace(
            mmsi=422000102, time=start + timedelta(hours=7, minutes=30),
            latitude=25.64, longitude=57.10, speed=10.5, course=85.0,
            name="MARIS", imo=9353905, callsign=None, ship_type=80, flag="IR", dwt=18736.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
    ]

    # Vessel 2: Only has a point BEFORE start_time (outside [start, end]) -> must be excluded
    v2_rows = [
        SimpleNamespace(
            mmsi=538001111, time=start - timedelta(minutes=45),
            latitude=25.20, longitude=55.50, speed=0.1, course=0.0,
            name="ANCHORED OLD", imo=9300001, callsign=None, ship_type=80, flag="MH", dwt=50000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="anchored_waiting",
        ),
    ]

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _rows_res(v1_rows + v2_rows),
            # Sanctions query matches MARIS by IMO
            _rows_res([("US", 9353905, None, "MARIS", "IRAN", None, None, None)]),
        ]
    )

    resp = await fetch_area_vessel_replay(
        db,
        lat_min=22.0,
        lon_min=54.0,
        lat_max=27.5,
        lon_max=60.5,
        start_time=start,
        hours=6.0,
        now=now,
    )

    assert resp.vessel_count == 1
    assert resp.truncated is False
    assert resp.hours == 6.0
    assert resp.start_time == start
    assert resp.end_time == start + timedelta(hours=6)

    track = resp.vessels[0]
    assert track.mmsi == 422000102
    assert track.name == "MARIS"
    assert track.is_sanctioned is True
    assert (track.sanction.certain, track.sanction.program) == (True, "IRAN")
    # 1 before + 2 clean inside + 1 after = 4 points (spike and 2nd after-point removed)
    assert len(track.points) == 4
    lats = [pt[1] for pt in track.points]
    assert 31.0 not in lats
    assert lats == [25.5, 25.55, 25.6, 25.62]


@pytest.mark.asyncio
async def test_fetch_area_vessel_replay_truncates_and_prioritizes_moving_vessels():
    start = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    # Stationary vessel with 1 point vs moving vessel with 3 points
    rows = [
        SimpleNamespace(
            mmsi=111000001, time=start + timedelta(hours=1),
            latitude=25.10, longitude=55.10, speed=0.0, course=0.0,
            name="STATIC ONE", imo=None, callsign=None, ship_type=80, flag="PA", dwt=None, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="at_port",
        ),
        SimpleNamespace(
            mmsi=222000002, time=start + timedelta(hours=1),
            latitude=25.20, longitude=55.20, speed=12.0, course=90.0,
            name="MOVING TANKER", imo=None, callsign=None, ship_type=80, flag="MH", dwt=100000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
        SimpleNamespace(
            mmsi=222000002, time=start + timedelta(hours=2),
            latitude=25.22, longitude=55.40, speed=12.5, course=90.0,
            name="MOVING TANKER", imo=None, callsign=None, ship_type=80, flag="MH", dwt=100000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_laden",
        ),
    ]

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _rows_res(rows),
            _rows_res([]),
        ]
    )

    resp = await fetch_area_vessel_replay(
        db,
        lat_min=22.0,
        lon_min=54.0,
        lat_max=27.5,
        lon_max=60.5,
        start_time=start,
        hours=24.0,
        max_vessels=1,
        now=now,
    )

    assert resp.truncated is True
    assert resp.vessel_count == 1
    assert resp.vessels[0].mmsi == 222000002


@pytest.mark.asyncio
async def test_fetch_area_vessel_replay_appends_live_vessel_position_near_now():
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    start = now - timedelta(hours=12)

    hist_rows = [
        SimpleNamespace(
            mmsi=352002518, time=now - timedelta(hours=4),
            latitude=40.70, longitude=28.60, speed=8.0, course=180.0,
            name="MUSA DZHALIL", imo=9766140, callsign=None, ship_type=89, flag="PA", dwt=None, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="in_transit_ballast",
        ),
    ]
    live_rows = [
        SimpleNamespace(
            mmsi=352002518, name="MUSA DZHALIL", imo=9766140, callsign=None, ship_type=89, flag="PA", dwt=None,
            dwt_source=None, length=None, beam=None, tanker_type=None, operational_state="in_transit_ballast",
            last_seen=now - timedelta(minutes=5), last_lat=40.74, last_lon=28.67, last_speed=2.1, last_course=190.0,
        ),
    ]

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _rows_res(hist_rows),
            _rows_res(live_rows),
            _rows_res([]),
        ]
    )

    resp = await fetch_area_vessel_replay(
        db,
        lat_min=39.0,
        lon_min=26.0,
        lat_max=42.0,
        lon_max=30.0,
        start_time=start,
        hours=12.0,
        now=now,
    )

    assert resp.vessel_count == 1
    assert len(resp.vessels[0].points) == 2
    assert resp.vessels[0].points[-1][1] == 40.74


@pytest.mark.asyncio
async def test_replay_sends_type_and_size_from_recorded_and_live_positions():
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    ship = dict(name="A", imo=None, callsign=None, ship_type=80, flag="PA", operational_state=None)
    # Known deadweight; a guessed one, so the length decides
    recorded = dict(ship, mmsi=1, dwt=300_000.0, dwt_source="registry", length=200.0, beam=32.0, tanker_type="crude")
    live = dict(ship, mmsi=2, dwt=300_000.0, dwt_source=None, length=183.0, beam=32.0, tanker_type=None)
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[
        _rows_res([SimpleNamespace(**recorded, time=now - timedelta(hours=4), latitude=40.7, longitude=28.6, speed=8.0, course=180.0)]),
        _rows_res([SimpleNamespace(**live, last_seen=now, last_lat=40.7, last_lon=28.7, last_speed=8.0, last_course=1.0)]),
        _rows_res([]),
    ])
    resp = await fetch_area_vessel_replay(
        db, lat_min=39.0, lon_min=26.0, lat_max=42.0, lon_max=30.0, start_time=now - timedelta(hours=12), hours=12.0, now=now,
    )
    tracks = {t.mmsi: (t.tanker_type, t.size_class, t.dwt) for t in resp.vessels}
    assert tracks == {1: ("crude", "VLCC", 300_000.0), 2: (None, "MR", None)}


@pytest.mark.asyncio
async def test_replay_endpoint_returns_400_on_oversized_bbox_or_hours():
    db = MagicMock()
    with pytest.raises(HTTPException) as exc_info:
        await get_area_vessel_replay(
            lat_min=-40.0,
            lon_min=-100.0,
            lat_max=50.0,
            lon_max=100.0,
            start_time=datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc),
            hours=24.0,
            max_vessels=250,
            db=db,
        )
    assert exc_info.value.status_code == 400
    assert "zoom in" in exc_info.value.detail.lower()

    with pytest.raises(ValueError, match="max 7 days"):
        await fetch_area_vessel_replay(
            db,
            lat_min=22.0,
            lon_min=54.0,
            lat_max=27.5,
            lon_max=60.5,
            start_time=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            hours=MAX_REPLAY_HOURS + 1,
        )

    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="future"):
        await fetch_area_vessel_replay(
            db,
            lat_min=22.0,
            lon_min=54.0,
            lat_max=27.5,
            lon_max=60.5,
            start_time=now + timedelta(hours=2),
            hours=24.0,
            now=now,
        )
