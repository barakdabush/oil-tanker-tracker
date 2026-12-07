"""Comprehensive regression & integration tests for GNSS spoofing-sink STS filtering.

Proves two core guarantees across live detection, API listing, and DB audit/cleanup:
1. ZERO DEGRADATION: genuine 2-vessel offshore STS transfers (including nearby
   independent transfers, sequential shuttle/bunkering transfers, and real STS
   running simultaneously near an active spoofing sink) are preserved and vessel
   positions are never altered.
2. SPOOFING-SINK REJECTION: simultaneous, expanding, and staggered/rolling GNSS
   spoofing sinks (mirroring live Hormuz/Gulf of Oman incidents) are suppressed
   at detection time before persisting, filtered at API read time, and cleaned
   + audited cleanly by the verification suite.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.alerts import list_sts_events
from app.models import STSEvent
from app.services import sts_detector as sts_mod
from app.services.sts_detector import STSDetector
from app.services.vessel_dedup_audit import cleanup_duplicate_vessels, verify_vessel_uniqueness
from app.utils.sts_spoofing import (
    classify_spoofing_sink_sts_clusters,
    detect_spoofing_sink_vessels,
    find_spoofing_sink_sts_event_ids,
)


def _vessel(
    mmsi: int,
    name: str,
    lat: float,
    lon: float,
    seen: datetime,
    *,
    imo: int | None = None,
    length: float = 180.0,
    beam: float = 32.0,
    dwt: float = 45000.0,
    draft: float = 11.0,
    speed: float = 0.2,
    flag: str | None = None,
    source: str = "openwaters:aishub",
) -> SimpleNamespace:
    return SimpleNamespace(
        mmsi=mmsi,
        imo=imo,
        name=name,
        length=length,
        beam=beam,
        dwt=dwt,
        draft=draft,
        flag=flag,
        last_lat=lat,
        last_lon=lon,
        last_seen=seen,
        last_speed=speed,
        last_source=source,
        ship_type=80,
    )


def _sts_evt(
    mmsi_a: int,
    mmsi_b: int,
    lat: float,
    lon: float,
    start_time: datetime,
    *,
    end_time: datetime | None = None,
    status: str = "detected",
    confidence: float = 0.5,
    distance_from_port_km: float = 42.0,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=mmsi_a,
        vessel_b_mmsi=mmsi_b,
        start_time=start_time,
        end_time=end_time or (start_time + timedelta(minutes=45)),
        lat=lat,
        lon=lon,
        distance_from_port_km=distance_from_port_km,
        vessel_a_draft_change=None,
        vessel_b_draft_change=None,
        estimated_volume_barrels=None,
        status=status,
        confidence=confidence,
    )


def _scal_res(items: list) -> MagicMock:
    res = MagicMock()
    res.scalars.return_value.all.return_value = items
    res.all.return_value = items
    res.scalar_one_or_none.return_value = items[0] if items else None
    return res


def _one_res(item) -> MagicMock:
    res = MagicMock()
    res.scalar_one_or_none.return_value = item
    return res


def _make_session_ctx(session: MagicMock) -> MagicMock:
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=session)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


@asynccontextmanager
async def _nested_cm():
    yield


# ─────────────────────────────────────────────────────────────────────────────
# 1. ZERO DEGRADATION TESTS — Real STS Transfers & Vessel Positions Preserved
# ─────────────────────────────────────────────────────────────────────────────


def test_no_degradation_genuine_two_ship_sts_and_nearby_independent_pairs_preserved():
    now = datetime(2026, 12, 6, 14, 0, 0, tzinfo=timezone.utc)

    # Real 2-ship STS in Laconian Gulf (25 m apart)
    v_a = _vessel(538001111, "NORDIC PRIDE", 36.45000, 22.85000, now, imo=9300001)
    v_b = _vessel(538002222, "NORDIC STAR", 36.45020, 22.85010, now, imo=9300002)

    # Second independent 2-ship STS 144 m away in Gibraltar offshore zone
    v_c = _vessel(224473460, "SPABUNKER CUARENTA", 35.91020, -5.33850, now, imo=9400001)
    v_d = _vessel(636020366, "SOLAR NAAMA", 35.91030, -5.33855, now, imo=9400002)
    v_e = _vessel(212104000, "OLYMPIC 1", 35.91120, -5.33940, now, imo=9400003)
    v_f = _vessel(258047000, "GULLFJELLET", 35.91130, -5.33945, now, imo=9400004)

    detection = detect_spoofing_sink_vessels([v_a, v_b, v_c, v_d, v_e, v_f])
    assert detection.sink_mmsis == frozenset()
    assert detection.clusters == ()


def test_no_degradation_duplicate_mmsi_on_same_hull_does_not_turn_two_ship_sts_into_spoofing_sink():
    now = datetime(2026, 12, 6, 14, 0, 0, tzinfo=timezone.utc)

    # Two real physical ships, where Ship A temporarily appears under both real + synthetic MMSI
    ship_a_real = _vessel(750907000, "MT. SHELIF", 25.71610, 55.09350, now, imo=9102241, length=340.0)
    ship_a_syn = _vessel(996928383, "SHELIF", 25.71612, 55.09350, now, imo=None, length=340.0, source="hormuz_now")
    ship_b = _vessel(636019001, "OCEAN PARTNER", 25.71630, 55.09360, now, imo=9350001, length=250.0)

    detection = detect_spoofing_sink_vessels([ship_a_real, ship_a_syn, ship_b])
    # Only 2 distinct physical hulls -> MUST NOT be misclassified as a 3-vessel spoofing sink
    assert detection.sink_mmsis == frozenset()
    assert detection.clusters == ()


def test_no_degradation_sequential_shuttle_and_bunkering_sts_events_preserved():
    """Real confirmed production patterns MUST survive spoofing-sink classification untouched."""
    base = datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc)

    # Pattern A (real confirmed prod case): TERRA services PERSEUS, then 1.84 h later moves 155 m to service GRACIAS
    terra_perseus = _sts_evt(
        205509590, 211518200, 52.5332, 5.4327,
        base - timedelta(minutes=110),
        end_time=base - timedelta(minutes=50),
        status="confirmed", confidence=0.7, distance_from_port_km=20.3,
    )
    terra_gracias = _sts_evt(
        211518200, 211706940, 52.5318, 5.4324,
        base,
        end_time=base + timedelta(minutes=60),
        status="confirmed", confidence=0.7, distance_from_port_km=20.3,
    )

    # Pattern B (real confirmed prod case): ASTREA services STEN FRIGG, then 15.8 h later services NIMBUS 39 m away
    astrea_sten = _sts_evt(
        255915980, 266466000, 55.6665, 11.0931,
        base + timedelta(hours=8),
        end_time=base + timedelta(hours=10),
        status="confirmed", confidence=0.7, distance_from_port_km=13.5,
    )
    astrea_nimbus = _sts_evt(
        266466000, 266468000, 55.6662, 11.0928,
        base + timedelta(hours=24),
        end_time=base + timedelta(hours=26),
        status="confirmed", confidence=0.7, distance_from_port_km=13.5,
    )

    # Pattern C (real confirmed prod case): Two distinct Gibraltar STS pairs 144 m & 15.5 h apart
    gib_1 = _sts_evt(
        224473460, 636020366, 35.9102, -5.3385,
        base + timedelta(hours=40),
        end_time=base + timedelta(hours=42),
        status="confirmed", confidence=0.7, distance_from_port_km=24.9,
    )
    gib_2 = _sts_evt(
        212104000, 258047000, 35.9112, -5.3394,
        base + timedelta(hours=25),
        end_time=base + timedelta(hours=27),
        status="confirmed", confidence=0.7, distance_from_port_km=24.8,
    )

    # Pattern D: Single standalone offshore STS in Gulf of Oman (FAREEDA 5 <-> DFT LONG)
    oman_real = _sts_evt(
        629009296, 990475203, 24.8665, 56.9273,
        base + timedelta(hours=9),
        end_time=base + timedelta(hours=12),
        status="confirmed", confidence=0.7, distance_from_port_km=48.4,
    )

    all_real = [terra_perseus, terra_gracias, astrea_sten, astrea_nimbus, gib_1, gib_2, oman_real]
    flagged = find_spoofing_sink_sts_event_ids(all_real)
    assert flagged == set()
    assert classify_spoofing_sink_sts_clusters(all_real) == []


# ─────────────────────────────────────────────────────────────────────────────
# 2. LIVE DETECTOR TESTS — Simultaneous, Expanding & Rolling Spoofing Sinks
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sts_detector_discards_spoofing_sink_while_detecting_real_sts_and_preserving_positions(monkeypatch):
    """Core integration test: in the same scan tick, a 5-ship GNSS spoofing sink
    generates ZERO STS encounters while a genuine 2-ship offshore STS 20 km away
    IS detected and persisted, and NO vessel positions are mutated."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    # 5 unrelated tankers snapped onto Gulf of Oman spoofing sink (25.1423, 56.9705) within 15 m
    spoof_vessels = [
        _vessel(271044691, "OTTOMAN COURTESY", 25.14230, 56.97050, now, imo=9410001),
        _vessel(636018206, "KASOS", 25.14232, 56.97051, now, imo=9410002),
        _vessel(636021344, "AFRICA", 25.14228, 56.97049, now, imo=9410003),
        _vessel(538011936, "EUNICE", 25.14225, 56.97050, now, imo=9410004),
        _vessel(538011989, "FIDELITY", 25.14234, 56.97052, now, imo=9410005),
    ]
    # Genuine 2-vessel offshore STS in Gulf of Oman (~30 km away from sink, 25 m hull-to-hull)
    real_a = _vessel(629009296, "FAREEDA 5", 24.86650, 56.92730, now, imo=9250001, draft=14.2)
    real_b = _vessel(636022001, "REAL PARTNER", 24.86665, 56.92740, now, imo=9250002, draft=9.4)

    original_coords = {v.mmsi: (v.last_lat, v.last_lon) for v in [*spoof_vessels, real_a, real_b]}

    # Scan 1: All 7 vessels visible -> ONLY (real_a, real_b) enters _active_encounters
    sess1 = MagicMock()
    sess1.execute = AsyncMock(side_effect=[_scal_res([*spoof_vessels, real_a, real_b]), _scal_res([])])
    sess1.add = MagicMock()
    sess1.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess1))

    detector = STSDetector()
    await detector.detect()

    real_pair_key = frozenset({real_a.mmsi, real_b.mmsi})
    assert set(sts_mod._active_encounters.keys()) == {real_pair_key}
    sess1.add.assert_not_called()

    # Verify ZERO vessel positions were altered by spoofing-sink filtering
    for v in [*spoof_vessels, real_a, real_b]:
        assert (v.last_lat, v.last_lon) == original_coords[v.mmsi]

    # Simulate 3 hours elapsed, real_a unloaded (-1.5 m) & real_b loaded (+1.5 m), then separated
    sts_mod._active_encounters[real_pair_key]["start_time"] = now - timedelta(hours=3)
    real_a_after = _vessel(629009296, "FAREEDA 5", 24.95, 56.99, now, imo=9250001, draft=12.7, speed=10.5)
    real_b_after = _vessel(636022001, "REAL PARTNER", 24.80, 56.85, now, imo=9250002, draft=10.9, speed=11.0)

    # Scan 2: real STS ends & persists as CONFIRMED, while spoofing sink still produces nothing
    sess2 = MagicMock()
    sess2.execute = AsyncMock(
        side_effect=[
            _scal_res([*spoof_vessels, real_a_after, real_b_after]),  # slow/active vessels
            _scal_res([]),                 # ports
            _scal_res([]),                 # nearby recent STSEvent check (none)
            _one_res(real_a_after),        # va lookup
            _one_res(real_b_after),        # vb lookup
            _one_res(None),                # AISGap mmsi_a
            _one_res(None),                # AISGap mmsi_b
            _one_res(None),                # existing_sts merge lookup
        ]
    )
    added_events: list[STSEvent] = []
    sess2.add = MagicMock(side_effect=lambda obj: added_events.append(obj))
    sess2.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess2))

    await detector.detect()

    assert sts_mod._active_encounters == {}
    assert len(added_events) == 1
    evt = added_events[0]
    assert {evt.vessel_a_mmsi, evt.vessel_b_mmsi} == {real_a.mmsi, real_b.mmsi}
    assert evt.status == "confirmed"
    assert evt.confidence == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_sts_detector_aborts_in_flight_encounter_when_spoofing_sink_expands(monkeypatch):
    """If pair (A, B) started in _active_encounters and later ships C & D snap onto
    the same coordinate, (A, B) must be purged rather than persisted as an ended STS."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    v_a = _vessel(511102038, "ORTA", 25.76586, 55.08629, now, imo=9510001)
    v_b = _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, now, imo=9510002)
    pair_key = frozenset({v_a.mmsi, v_b.mmsi})

    # Pre-seed an in-flight encounter that has already been running for 45 min
    sts_mod._active_encounters[pair_key] = {
        "vessel_a_mmsi": v_a.mmsi,
        "vessel_b_mmsi": v_b.mmsi,
        "start_time": now - timedelta(minutes=45),
        "lat": 25.76586,
        "lon": 55.08626,
        "distance_from_port_km": 13.2,
        "va_initial_draft": 10.0,
        "vb_initial_draft": 10.0,
    }

    # Now a 3rd and 4th vessel snap onto the exact same spoofing sink coordinate!
    v_c = _vessel(996626131, "RUDRA SHAKTHI", 25.76590, 55.08625, now)
    v_d = _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, now, imo=9510004)

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=[_scal_res([v_a, v_b, v_c, v_d]), _scal_res([])])
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert sts_mod._active_encounters == {}
    sess.add.assert_not_called()


@pytest.mark.asyncio
async def test_sts_detector_suppresses_rolling_staggered_spoofing_sink_and_deletes_earlier_sibling(monkeypatch):
    """Mirrors the user's screenshot at (25.7659, 55.0862):
    - 15:18: SHELIF <-> RUDRA SHAKTHI persisted when only 2 ships were there.
    - 15:28: MARINE CHARGE <-> RUDRA SHAKTHI ends at the same 19 m spot.
    Detector must reject the new candidate AND delete the earlier sibling row."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    earlier_sibling = _sts_evt(
        750907000, 996626131, 25.76573, 55.08617,
        now - timedelta(minutes=50),
        end_time=now - timedelta(minutes=15),
        status="detected", confidence=0.2, distance_from_port_km=13.2,
    )

    # New encounter between MARINE CHARGE and RUDRA SHAKTHI just ended 19 m away
    pair_key = frozenset({563180700, 996626131})
    sts_mod._active_encounters[pair_key] = {
        "vessel_a_mmsi": 563180700,
        "vessel_b_mmsi": 996626131,
        "start_time": now - timedelta(minutes=40),
        "lat": 25.76590,
        "lon": 55.08617,
        "distance_from_port_km": 13.2,
        "va_initial_draft": None,
        "vb_initial_draft": None,
    }

    executed_stmts = []

    async def fake_execute(stmt):
        executed_stmts.append(stmt)
        if len(executed_stmts) == 1:
            return _scal_res([])               # vessels (already separated)
        if len(executed_stmts) == 2:
            return _scal_res([])               # ports
        if len(executed_stmts) == 3:
            return _scal_res([earlier_sibling])  # nearby recent STSEvent query
        return MagicMock()                     # DELETE stale sibling STSEvent

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=fake_execute)
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert sts_mod._active_encounters == {}
    sess.add.assert_not_called()
    assert len(executed_stmts) == 4
    assert str(executed_stmts[3]).upper().startswith("DELETE FROM STS_EVENTS")
    sess.commit.assert_awaited_once()


# ─────────────────────────────────────────────────────────────────────────────
# 3. API READ-TIME GUARD & AUDIT/CLEANUP TESTS
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_sts_events_filters_spoofing_sink_burst_without_hiding_real_sts():
    now = datetime(2026, 12, 6, 15, 48, 0, tzinfo=timezone.utc)

    # Exact screenshot spoofing sink at (25.7659, 55.0862): 5 fake 20% STS events across 5 tankers
    spoof_events = [
        _sts_evt(511102038, 563180700, 25.76586, 55.08629, now, confidence=0.2, distance_from_port_km=13.2),
        _sts_evt(511102038, 996626131, 25.76590, 55.08625, now, confidence=0.2, distance_from_port_km=13.2),
        _sts_evt(403738380, 563180700, 25.76586, 55.08624, now, confidence=0.2, distance_from_port_km=13.2),
        _sts_evt(563180700, 996626131, 25.76590, 55.08617, now - timedelta(minutes=20), confidence=0.2, distance_from_port_km=13.2),
        _sts_evt(750907000, 996626131, 25.76573, 55.08617, now - timedelta(minutes=30), confidence=0.2, distance_from_port_km=13.2),
    ]
    # Real offshore STS event sitting behind the spoofing burst
    real_evt = _sts_evt(
        305043000, 636013337, 34.4587, 33.3255,
        now - timedelta(hours=2),
        status="confirmed", confidence=0.7, distance_from_port_km=28.7,
    )

    vessel_meta = [
        SimpleNamespace(mmsi=305043000, name="LOVE", imo=9301111, length=183.0, dwt=46000.0, flag="AG"),
        SimpleNamespace(mmsi=636013337, name="CHEM HELEN", imo=9302222, length=180.0, dwt=45000.0, flag="LR"),
    ]

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _scal_res([*spoof_events, real_evt]),  # STSEvent query
            _scal_res([]),                         # ports query
            _scal_res(vessel_meta),                # vessel enrichment query
        ]
    )

    result = await list_sts_events(status=None, days=30, limit=2, deduplicate=True, db=db)

    assert len(result) == 1
    assert result[0].id == real_evt.id
    assert result[0].vessel_a_name == "LOVE"
    assert result[0].vessel_b_name == "CHEM HELEN"


@pytest.mark.asyncio
async def test_audit_and_cleanup_remove_spoofing_sink_sts_while_keeping_real_sts_and_vessels_intact():
    now = datetime(2026, 12, 6, 16, 0, 0, tzinfo=timezone.utc)

    # All vessels are legitimate tracked ships — cleanup MUST NOT retire or alter any of them
    vessels = [
        _vessel(511102038, "ORTA", 25.76586, 55.08629, now, imo=9211664, flag="PW"),
        _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, now, imo=9102241, flag="SG"),
        _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, now, imo=9134361, flag="SA"),
        _vessel(305043000, "LOVE", 34.4587, 33.3255, now, imo=9515163, flag="AG"),
        _vessel(636013337, "CHEM HELEN", 34.4589, 33.3256, now, imo=9235892, flag="LR"),
    ]
    spoof_1 = _sts_evt(511102038, 563180700, 25.76586, 55.08629, now, confidence=0.2)
    spoof_2 = _sts_evt(403738380, 563180700, 25.76586, 55.08624, now, confidence=0.2)
    spoof_3 = _sts_evt(511102038, 403738380, 25.76587, 55.08625, now, confidence=0.2)
    real_sts = _sts_evt(305043000, 636013337, 34.4587, 33.3255, now, status="confirmed", confidence=0.7)

    # 1. verify_vessel_uniqueness flags the 3 spoofing-sink STS rows (FAIL) and NOT the real STS
    db_audit_fail = MagicMock()
    db_audit_fail.execute = AsyncMock(
        side_effect=[
            _scal_res(vessels),
            _scal_res([spoof_1, spoof_2, spoof_3, real_sts]),
        ]
    )
    audit_fail = await verify_vessel_uniqueness(db_audit_fail, active_within_hours=24)
    assert audit_fail["status"] == "FAIL"
    assert audit_fail["counts"]["spoofing_sink_sts_events"] == 3
    assert audit_fail["total_violations"] == 3
    assert len(audit_fail["spoofing_sink_sts_events"]) == 1
    assert audit_fail["spoofing_sink_sts_events"][0]["distinct_vessel_count"] == 3

    # 2. cleanup_duplicate_vessels hard-deletes ONLY the 3 spoofing-sink STS rows; all vessels stay positioned
    executed_cleanup = []

    async def fake_cleanup_exec(stmt):
        executed_cleanup.append(stmt)
        if len(executed_cleanup) == 1:
            return _scal_res(vessels)
        if len(executed_cleanup) == 2:
            return _scal_res(vessels)
        if len(executed_cleanup) == 3:
            return _scal_res([spoof_1, spoof_2, spoof_3, real_sts])
        return MagicMock()

    db_cleanup = MagicMock()
    db_cleanup.begin_nested = MagicMock(side_effect=_nested_cm)
    db_cleanup.execute = AsyncMock(side_effect=fake_cleanup_exec)
    db_cleanup.commit = AsyncMock()

    summary = await cleanup_duplicate_vessels(db_cleanup, dry_run=False)
    assert summary["deleted_spoofing_sts_count"] == 3
    assert summary["deleted_sts_count"] == 0
    assert summary["total_retired_mmsis"] == 0
    assert summary["total_resolved"] == 3
    deleted_ids = {item["id"] for item in summary["deleted_spoofing_sts_events"]}
    assert deleted_ids == {str(spoof_1.id), str(spoof_2.id), str(spoof_3.id)}
    assert str(real_sts.id) not in deleted_ids
    assert str(executed_cleanup[3]).upper().startswith("DELETE FROM STS_EVENTS")
    db_cleanup.commit.assert_awaited_once()

    # Verify zero vessel positions were lost or cleared
    for v in vessels:
        assert v.last_lat is not None and v.last_lon is not None

    # 3. After cleanup, verify_vessel_uniqueness with only real_sts remaining returns PASS
    db_audit_pass = MagicMock()
    db_audit_pass.execute = AsyncMock(
        side_effect=[
            _scal_res(vessels),
            _scal_res([real_sts]),
        ]
    )
    audit_pass = await verify_vessel_uniqueness(db_audit_pass, active_within_hours=24)
    assert audit_pass["status"] == "PASS"
    assert audit_pass["total_violations"] == 0
    assert audit_pass["counts"]["spoofing_sink_sts_events"] == 0
