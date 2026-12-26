"""Unit tests for GNSS spoofing / EW sink detection, KPIs, and replay spoof filtering."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.gnss_spoofing_detector import (
    _merge_clusters_into_events,
    build_spoofing_overview,
    classify_spoofing_severity,
    detect_spoofing_sinks_in_slice,
    dwt_to_mbbl,
    filter_clusters_by_kinematic_jump,
    identify_spoofed_point_keys,
    resolve_maritime_region,
)
from app.services.vessel_replay import fetch_area_vessel_replay


def _rows_res(rows: list):
    res = MagicMock()
    res.all.return_value = rows
    res.scalars.return_value.all.return_value = rows
    return res


def test_detect_spoofing_sinks_in_slice_catches_fujairah_sink_and_ignores_spread_vessels():
    ts = datetime(2026, 12, 6, 13, 45, 0, tzinfo=timezone.utc)

    # 6 distinct tankers snapped within ~100m at Fujairah offshore sink (25.142, 56.971)
    sink_rows = [
        SimpleNamespace(
            mmsi=352003200 + i,
            time=ts + timedelta(minutes=i),
            latitude=25.142 + (i * 0.0001),
            longitude=56.971 + (i * 0.0001),
            name=f"SPOOFED {i}",
            flag="PA",
            dwt=50000.0,
        )
        for i in range(6)
    ]

    # 10 real tankers moored 250m apart along a Rotterdam oil terminal berth -> must NOT chain/trigger!
    berth_rows = [
        SimpleNamespace(
            mmsi=244001000 + i,
            time=ts,
            latitude=51.888 + i * 0.0023,  # ~255m apart
            longitude=4.318,
            name=f"ROTTERDAM BERTH {i}",
            flag="NL",
            dwt=80000.0,
        )
        for i in range(10)
    ]

    clusters = detect_spoofing_sinks_in_slice(sink_rows + berth_rows)
    assert len(clusters) == 1
    cl = clusters[0]
    assert cl.vessel_count == 6
    assert cl.mmsis == {352003200 + i for i in range(6)}
    assert cl.radius_km < 0.2
    assert resolve_maritime_region(cl.center_lat, cl.center_lon) == "Gulf of Oman / Fujairah"
    assert classify_spoofing_severity(6) == "moderate"
    assert classify_spoofing_severity(12) == "high"
    assert classify_spoofing_severity(68) == "severe"
    assert dwt_to_mbbl(1_000_000.0) == pytest.approx(7.33)


def test_merge_clusters_into_events_consolidates_multi_hour_burst():
    t0 = datetime(2026, 12, 6, 13, 30, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    slice1 = [
        SimpleNamespace(
            mmsi=352000000 + i, time=t0, latitude=25.142, longitude=56.971,
            name=f"SHIP {i}", flag="PA", dwt=40000.0,
        )
        for i in range(6)
    ]
    slice2 = [
        SimpleNamespace(
            mmsi=352000000 + i, time=t0 + timedelta(hours=1), latitude=25.143, longitude=56.970,
            name=f"SHIP {i}", flag="PA", dwt=40000.0,
        )
        for i in range(4, 15)
    ]

    c1 = detect_spoofing_sinks_in_slice(slice1)
    c2 = detect_spoofing_sinks_in_slice(slice2)
    merged = _merge_clusters_into_events(c1 + c2, now=now)

    assert len(merged) == 1
    ev = merged[0]
    assert ev["region_name"] == "Gulf of Oman / Fujairah"
    assert ev["total_vessel_count"] == 15
    assert ev["peak_vessel_count"] == 11
    assert ev["severity"] == "high"
    assert ev["status"] == "ended"
    assert ev["impacted_dwt"] == pytest.approx(15 * 40000.0)


@pytest.mark.asyncio
async def test_build_spoofing_overview_computes_kpis_and_trend():
    now = datetime(2026, 12, 7, 16, 0, 0, tzinfo=timezone.utc)

    ev_active = SimpleNamespace(
        id=uuid.uuid4(),
        region_name="Gulf of Oman / Fujairah",
        center_lat=25.142,
        center_lon=56.971,
        radius_km=0.9,
        started_at=now - timedelta(hours=2),
        last_seen_at=now - timedelta(minutes=10),
        ended_at=None,
        status="active",
        severity="severe",
        peak_vessel_count=41,
        total_vessel_count=68,
        impacted_dwt=3_000_000.0,
        affected_mmsis=list(range(100, 168)),
        sample_vessels=[{"mmsi": 100, "name": "INTERSTELLAR", "flag": "PA", "dwt": 110000.0}],
    )
    ev_recent = SimpleNamespace(
        id=uuid.uuid4(),
        region_name="Red Sea / Bab el-Mandeb",
        center_lat=12.8,
        center_lon=43.2,
        radius_km=0.8,
        started_at=now - timedelta(days=3),
        last_seen_at=now - timedelta(days=3) + timedelta(hours=1),
        ended_at=now - timedelta(days=3) + timedelta(hours=1),
        status="ended",
        severity="moderate",
        peak_vessel_count=6,
        total_vessel_count=6,
        impacted_dwt=400_000.0,
        affected_mmsis=list(range(200, 206)),
        sample_vessels=[],
    )

    db = MagicMock()
    db.execute = AsyncMock(return_value=_rows_res([ev_active, ev_recent]))

    overview = await build_spoofing_overview(db, hours=168, now=now)
    assert overview.kpis.active_zones == 1
    assert overview.kpis.events_24h == 1
    assert overview.kpis.events_7d == 2
    assert overview.kpis.impacted_tankers_24h == 68
    assert overview.kpis.impacted_tankers_7d == 74
    assert overview.kpis.peak_severity_24h == "severe"
    assert overview.kpis.trend_7d == "escalating"
    assert overview.kpis.most_affected_region == "Gulf of Oman / Fujairah"
    assert overview.kpis.estimated_mbbl_24h == pytest.approx(dwt_to_mbbl(3_000_000.0))
    assert len(overview.events) == 2
    assert overview.events[0].sample_vessels[0].name == "INTERSTELLAR"


@pytest.mark.asyncio
async def test_replay_hide_spoofed_strips_sink_and_impossible_speed_fixes():
    start = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    # 6 ships: each starts at its real position, snaps to (25.142, 56.971) at 13:40, returns at 15:40
    rows = []
    for i in range(6):
        mmsi = 352000100 + i
        real_lat = 24.50 + i * 0.06
        real_lon = 56.80 + i * 0.04
        rows.extend([
            SimpleNamespace(
                mmsi=mmsi, time=start + timedelta(minutes=30),
                latitude=real_lat, longitude=real_lon, speed=1.0, course=90.0,
                name=f"TANKER {i}", imo=None, callsign=None, ship_type=80, flag="PA", dwt=50000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="anchored_waiting",
            ),
            SimpleNamespace(
                mmsi=mmsi, time=start + timedelta(hours=1, minutes=40),
                latitude=25.142, longitude=56.971, speed=0.2, course=0.0,
                name=f"TANKER {i}", imo=None, callsign=None, ship_type=80, flag="PA", dwt=50000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="anchored_waiting",
            ),
            SimpleNamespace(
                mmsi=mmsi, time=start + timedelta(hours=3, minutes=40),
                latitude=real_lat + 0.002, longitude=real_lon + 0.002, speed=0.5, course=90.0,
                name=f"TANKER {i}", imo=None, callsign=None, ship_type=80, flag="PA", dwt=50000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="anchored_waiting",
            ),
        ])

    # Add an impossible-speed inland fix (42.5 kn) on ship 0
    rows.append(
        SimpleNamespace(
            mmsi=352000100, time=start + timedelta(minutes=45),
            latitude=24.57, longitude=56.03, speed=42.5, course=180.0,
            name="TANKER 0", imo=None, callsign=None, ship_type=80, flag="PA", dwt=50000.0, dwt_source="registry", length=None, beam=None, tanker_type=None, operational_state="anchored_waiting",
        )
    )
    rows.sort(key=lambda r: (r.mmsi, r.time))

    db = MagicMock()
    db.execute = AsyncMock(side_effect=[_rows_res(rows), _rows_res([])])

    resp = await fetch_area_vessel_replay(
        db,
        lat_min=24.0,
        lon_min=55.8,
        lat_max=26.0,
        lon_max=57.8,
        start_time=start,
        hours=6.0,
        hide_spoofed=True,
        now=now,
    )

    # 6 sink fixes + 1 impossible-speed fix = 7 spoofed points stripped
    assert resp.spoofed_points_filtered == 7
    assert resp.vessel_count == 6
    for track in resp.vessels:
        # None of the returned points should be at the (25.142, 56.971) sink
        assert all(not (abs(pt[1] - 25.142) < 0.005 and abs(pt[2] - 56.971) < 0.005) for pt in track.points)
        assert len(track.points) == 2


def test_filter_clusters_by_kinematic_jump_rejects_port_waiting_basin_and_accepts_fujairah_sink():
    t_sink = datetime(2026, 12, 6, 14, 0, 0, tzinfo=timezone.utc)

    # 1) Rotterdam waiting basin: 6 tankers rafted within 80m after approaching slowly at ~5 kn over 2h
    rotterdam_rows = [
        SimpleNamespace(
            mmsi=244005000 + i,
            time=t_sink,
            latitude=51.8880 + i * 0.0001,
            longitude=4.3180 + i * 0.0001,
            name=f"WAITING {i}",
            flag="NL",
            dwt=15000.0,
        )
        for i in range(6)
    ]
    # 2) Fujairah EW sink: 6 tankers snapped within 80m after jumping ~55 km in 50 min (~35 kn)
    fujairah_rows = [
        SimpleNamespace(
            mmsi=352008000 + i,
            time=t_sink,
            latitude=25.1420 + i * 0.0001,
            longitude=56.9710 + i * 0.0001,
            name=f"SPOOFED {i}",
            flag="PA",
            dwt=85000.0,
        )
        for i in range(6)
    ]

    raw_clusters = detect_spoofing_sinks_in_slice(rotterdam_rows + fujairah_rows)
    assert len(raw_clusters) == 2

    tracks_by_mmsi: dict[int, list[tuple[float, float, float]]] = {}
    # Rotterdam ships approached 15 km slowly over 2h (~4 kn) or stayed moored at the basin
    for i in range(6):
        mmsi = 244005000 + i
        if i < 3:
            tracks_by_mmsi[mmsi] = [
                ((t_sink - timedelta(hours=2)).timestamp(), 51.8880 + 0.13, 4.3180),  # ~14.5 km in 2h = ~3.9 kn
                (t_sink.timestamp(), 51.8880 + i * 0.0001, 4.3180 + i * 0.0001),
            ]
        else:
            tracks_by_mmsi[mmsi] = [
                ((t_sink - timedelta(hours=2)).timestamp(), 51.8881, 4.3181),  # moored in place
                (t_sink.timestamp(), 51.8880 + i * 0.0001, 4.3180 + i * 0.0001),
            ]

    # Fujairah ships jumped ~55 km in 50 min (~35 kn) and snapped back 1h later
    for i in range(6):
        mmsi = 352008000 + i
        real_lat = 24.64 + i * 0.02
        real_lon = 56.97
        tracks_by_mmsi[mmsi] = [
            ((t_sink - timedelta(minutes=50)).timestamp(), real_lat, real_lon),
            (t_sink.timestamp(), 25.1420 + i * 0.0001, 56.9710 + i * 0.0001),
            ((t_sink + timedelta(minutes=60)).timestamp(), real_lat + 0.005, real_lon),
        ]

    confirmed = filter_clusters_by_kinematic_jump(raw_clusters, tracks_by_mmsi)
    assert len(confirmed) == 1
    assert resolve_maritime_region(confirmed[0].center_lat, confirmed[0].center_lon) == "Gulf of Oman / Fujairah"
    assert all(meta.get("jumped") is True for meta in confirmed[0].vessel_meta.values())


def test_identify_spoofed_point_keys_ignores_slow_port_waiting_vessels():
    t0 = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
    points_by_mmsi: dict[int, list[SimpleNamespace]] = {}
    # 6 ships waiting side-by-side in Antwerp lock approach after slow 4 kn transit
    for i in range(6):
        mmsi = 205001000 + i
        points_by_mmsi[mmsi] = [
            SimpleNamespace(time=t0, latitude=51.200, longitude=4.350, speed=4.0),
            SimpleNamespace(
                time=t0 + timedelta(hours=2),
                latitude=51.280 + i * 0.0001,  # ~8.9 km in 2h = ~2.4 kn
                longitude=4.350 + i * 0.0001,
                speed=0.2,
            ),
            SimpleNamespace(
                time=t0 + timedelta(hours=4),
                latitude=51.280 + i * 0.0001,
                longitude=4.350 + i * 0.0001,
                speed=0.1,
            ),
        ]

    spoofed = identify_spoofed_point_keys(points_by_mmsi)
    assert spoofed == set()

