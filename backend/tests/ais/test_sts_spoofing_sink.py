"""Comprehensive regression & integration tests for GNSS spoofing-sink STS filtering.

Proves two core guarantees across live detection, API listing, and DB audit/cleanup:
1. ZERO DEGRADATION: genuine 2-vessel offshore STS transfers (including nearby
   independent transfers, duplicate-MMSI same-hull representations, sequential
   shuttle/bunkering transfers, genuine STS hours after a spoofing burst, and
   unrelated in-flight STS when one ship later enters a distant sink) are
   preserved and vessel positions are never altered.
2. SPOOFING-SINK REJECTION: simultaneous, expanding, active-orphan, rolling
   concurrent, and non-overlapping tight-window (Criterion 2) GNSS spoofing
   sinks — including at Arctic latitudes and across the ±180° dateline — are
   suppressed at detection time, filtered cleanly through status/dedup API
   queries, and cleaned + audited by the verification suite.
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
    find_active_sink_orphan_event_ids,
    find_spoofing_sink_sts_event_ids,
    lon_bbox_ranges,
    verify_sts_event_tracks,
)

@pytest.fixture(autouse=True)
def _skip_event_types(monkeypatch):
    """These tests script every database reply of the filter; types have their own tests."""
    monkeypatch.setattr("app.services.sts_classification.add_event_types", AsyncMock(side_effect=lambda _db, events: events))


@pytest.fixture(autouse=True)
def _reset_active_encounters():
    sts_mod._active_encounters.clear()
    yield
    sts_mod._active_encounters.clear()


@pytest.fixture(autouse=True)
def record_open_meetings(monkeypatch):
    """The list of ongoing meetings is written in its own session and has its own tests."""
    record = AsyncMock()
    monkeypatch.setattr(sts_mod, "record_open_meetings", record)
    return record


@pytest.fixture(autouse=True)
def _no_sts_evidence_queries(monkeypatch):
    """These tests script every DB result, so keep heading/draft/sanction lookups out of them."""
    monkeypatch.setattr(sts_mod, "latest_headings", AsyncMock(return_value={}))
    monkeypatch.setattr(sts_mod, "assess_event", AsyncMock())
    monkeypatch.setattr(sts_mod, "is_surely_sanctioned", AsyncMock(return_value=False))
    monkeypatch.setattr(sts_mod, "refresh_evidence", AsyncMock(return_value=0))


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
    omit_end_time: bool = False,
    status: str = "detected",
    confidence: float = 0.5,
    distance_from_port_km: float = 42.0,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=mmsi_a,
        vessel_b_mmsi=mmsi_b,
        start_time=start_time,
        end_time=None if omit_end_time else (end_time or (start_time + timedelta(minutes=45))),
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

    # Two independent 2-ship STS pairs 144 m apart in Gibraltar offshore zone
    v_c = _vessel(224473460, "SPABUNKER CUARENTA", 35.91020, -5.33850, now, imo=9400001)
    v_d = _vessel(636020366, "SOLAR NAAMA", 35.91030, -5.33855, now, imo=9400002)
    v_e = _vessel(212104000, "OLYMPIC 1", 35.91120, -5.33940, now, imo=9400003)
    v_f = _vessel(258047000, "GULLFJELLET", 35.91130, -5.33945, now, imo=9400004)

    detection = detect_spoofing_sink_vessels([v_a, v_b, v_c, v_d, v_e, v_f])
    assert detection.sink_mmsis == frozenset()
    assert detection.clusters == ()


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_other_recordings")
async def test_no_degradation_duplicate_mmsi_on_same_hull_preserved_end_to_end(monkeypatch):
    """When physical Ship A temporarily appears under both real + synthetic MMSI while
    doing a genuine 2-ship offshore STS with Ship B, NONE of the layers (live detector,
    event classifier, API listing, audit, or cleanup) may misclassify it as a 3-ship sink."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    ship_a_real = _vessel(750907000, "MT. SHELIF", 25.71610, 55.09350, now, imo=9102241, length=340.0, flag="DZ")
    ship_a_syn = _vessel(996928383, "SHELIF", 25.71612, 55.09350, now, imo=None, length=340.0, source="hormuz_now")
    ship_b = _vessel(636019001, "OCEAN PARTNER", 25.71630, 55.09360, now, imo=9350001, length=250.0, flag="LR")
    vessels_by_mmsi = {v.mmsi: v for v in (ship_a_real, ship_a_syn, ship_b)}

    # 1. Snapshot classifier sees only 2 distinct physical hulls
    detection = detect_spoofing_sink_vessels([ship_a_real, ship_a_syn, ship_b])
    assert detection.sink_mmsis == frozenset()
    assert detection.clusters == ()

    # 2. Event classifier with vessels_by_mmsi sees only 2 distinct physical hulls across (A_real, B) + (A_syn, B)
    evt_real = _sts_evt(750907000, 636019001, 25.71620, 55.09355, now - timedelta(hours=3), end_time=now, status="confirmed", confidence=0.7)
    evt_syn = _sts_evt(996928383, 636019001, 25.71621, 55.09355, now - timedelta(hours=3), end_time=now, status="confirmed", confidence=0.7)
    assert find_spoofing_sink_sts_event_ids([evt_real, evt_syn], vessels_by_mmsi=vessels_by_mmsi) == set()

    # 3. STSDetector Scan 1 -> both (A_real, B) & (A_syn, B) enter _active_encounters (not self-STS)
    sess1 = MagicMock()
    sess1.execute = AsyncMock(side_effect=[_scal_res([ship_a_real, ship_a_syn, ship_b]), _scal_res([])])
    sess1.add = MagicMock()
    sess1.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess1))
    await STSDetector().detect()
    assert frozenset({ship_a_real.mmsi, ship_b.mmsi}) in sts_mod._active_encounters
    assert frozenset({ship_a_real.mmsi, ship_a_syn.mmsi}) not in sts_mod._active_encounters

    # 4. STSDetector Scan 2 (vessels separate after 3h) -> rolling sink check collapses A_real+A_syn to 1 hull and persists!
    for enc in sts_mod._active_encounters.values():
        enc["start_time"] = now - timedelta(hours=3)
    ship_a_real_after = _vessel(750907000, "MT. SHELIF", 25.90, 55.30, now, imo=9102241, length=340.0, speed=11.0, flag="DZ")
    ship_a_syn_after = _vessel(996928383, "SHELIF", 25.90, 55.30, now, imo=None, length=340.0, speed=11.0, source="hormuz_now")
    ship_b_after = _vessel(636019001, "OCEAN PARTNER", 25.50, 54.90, now, imo=9350001, length=250.0, speed=11.0, flag="LR")

    sess2 = MagicMock()
    sess2.execute = AsyncMock(
        side_effect=[
            _scal_res([ship_a_real_after, ship_a_syn_after, ship_b_after]),  # active vessels
            _scal_res([]),                 # ports
            _scal_res([]),                 # nearby recent STSEvent check
            _scal_res([]),                 # VesselPosition track verification (sparse -> fail-open)
            _one_res(ship_a_real_after), _one_res(ship_b_after), _one_res(None), _one_res(None), _one_res(None),
            _one_res(ship_a_syn_after), _one_res(ship_b_after), _one_res(None), _one_res(None), _one_res(None),
        ]
    )
    added_events: list[STSEvent] = []
    sess2.add = MagicMock(side_effect=lambda obj: added_events.append(obj))
    sess2.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess2))
    await STSDetector().detect()
    assert len(added_events) == 2  # Genuine STS NOT falsely discarded as 3-vessel spoofing sink!

    # 5. API list_sts_events preserves genuine STS even when both (A_real, B) & (A_syn, B) exist
    db_api = MagicMock()
    db_api.execute = AsyncMock(
        side_effect=[
            _scal_res([evt_real, evt_syn]),
            _scal_res([]),
            _scal_res([ship_a_real, ship_a_syn, ship_b]),
        ]
    )
    api_result = await list_sts_events(status=None, days=30, limit=10, deduplicate=True, db=db_api)
    assert len(api_result) == 2

    # 6. verify_vessel_uniqueness does NOT flag evt_real / evt_syn as spoofing_sink_sts_events
    db_audit = MagicMock()
    db_audit.execute = AsyncMock(
        side_effect=[
            _scal_res([ship_a_real, ship_a_syn, ship_b]),
            _scal_res([evt_real, evt_syn]),
        ]
    )
    audit = await verify_vessel_uniqueness(db_audit, active_within_hours=24)
    assert audit["counts"]["spoofing_sink_sts_events"] == 0


def test_no_degradation_sequential_shuttle_and_bunkering_sts_events_preserved():
    """Real confirmed production patterns & sequential mother-VLCC lightering MUST survive untouched."""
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

    # Pattern C: Sequential shuttle lightering at stationary mother VLCC with 20-min turnaround
    vlcc_shuttle_1 = _sts_evt(
        538009001, 538009002, 28.10000, -94.20000,
        base + timedelta(hours=30),
        end_time=base + timedelta(hours=32),
        status="confirmed", confidence=0.8, distance_from_port_km=65.0,
    )
    vlcc_shuttle_2 = _sts_evt(
        538009001, 538009003, 28.10035, -94.20010,  # ~40 m away, starts 20 min after shuttle 1 ended
        base + timedelta(hours=32, minutes=20),
        end_time=base + timedelta(hours=34, minutes=20),
        status="confirmed", confidence=0.8, distance_from_port_km=65.0,
    )

    # Pattern D (real confirmed prod case): Two distinct Gibraltar STS pairs 144 m & 15.5 h apart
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

    # Pattern E: Single standalone offshore STS in Gulf of Oman (FAREEDA 5 <-> DFT LONG)
    oman_real = _sts_evt(
        629009296, 990475203, 24.8665, 56.9273,
        base + timedelta(hours=9),
        end_time=base + timedelta(hours=12),
        status="confirmed", confidence=0.7, distance_from_port_km=48.4,
    )

    all_real = [
        terra_perseus, terra_gracias,
        astrea_sten, astrea_nimbus,
        vlcc_shuttle_1, vlcc_shuttle_2,
        gib_1, gib_2,
        oman_real,
    ]
    assert find_spoofing_sink_sts_event_ids(all_real) == set()
    assert classify_spoofing_sink_sts_clusters(all_real) == []


def test_criterion_2_non_overlapping_tight_window_rolling_sink_and_no_12h_double_window():
    """Verify Criterion 2 directly:
    - 4+ non-overlapping distinct hulls inside <=75 m within a single 6h forward window ARE flagged.
    - 4 distinct hulls spread across 11h (00:00, 05:30, 11:00) MUST NOT be flagged by a 12h double window."""
    base = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)

    # Part A: Genuine non-overlapping rolling spoofing sink (4 ships inside 20 m within 4.5 hours)
    roll_1 = _sts_evt(100000001, 100000002, 25.76580, 55.08620, base, end_time=base + timedelta(minutes=30))
    roll_2 = _sts_evt(100000003, 100000004, 25.76585, 55.08622, base + timedelta(hours=2), end_time=base + timedelta(hours=2, minutes=30))
    roll_3 = _sts_evt(100000002, 100000004, 25.76582, 55.08621, base + timedelta(hours=4), end_time=base + timedelta(hours=4, minutes=30))

    clusters = classify_spoofing_sink_sts_clusters([roll_1, roll_2, roll_3])
    assert len(clusters) == 1
    assert clusters[0].is_concurrent_crowd is False
    assert clusters[0].distinct_hull_count == 4
    assert set(clusters[0].event_ids) == {roll_1.id, roll_2.id, roll_3.id}

    # Part B: 4 vessels spread across 11 hours (00:00, 05:30, 11:00) -> max 3 vessels in any 6h forward window
    spread_1 = _sts_evt(200000001, 200000002, 35.10000, 22.10000, base, end_time=base + timedelta(minutes=45))
    spread_2 = _sts_evt(200000002, 200000003, 35.10005, 22.10002, base + timedelta(hours=5, minutes=30), end_time=base + timedelta(hours=6, minutes=15))
    spread_3 = _sts_evt(200000003, 200000004, 35.10002, 22.10001, base + timedelta(hours=11), end_time=base + timedelta(hours=11, minutes=45))
    assert find_spoofing_sink_sts_event_ids([spread_1, spread_2, spread_3]) == set()


def test_no_transitive_chaining_preserves_genuine_sts_hours_after_spoofing_burst():
    """A genuine confirmed STS occurring 5.5 hours after a concurrent spoofing burst (55 m away)
    MUST NOT be pulled into the spoofing cluster via transitive chaining or Criterion 2."""
    base = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)

    spoof_1 = _sts_evt(511102038, 563180700, 25.76586, 55.08629, base, end_time=base + timedelta(minutes=35), confidence=0.2)
    spoof_2 = _sts_evt(563180700, 403738380, 25.76588, 55.08625, base + timedelta(minutes=5), end_time=base + timedelta(minutes=40), confidence=0.2)
    real_later = _sts_evt(
        305043000, 636013337, 25.76635, 55.08629,  # ~55 m away, 5.5 hours after jamming ended
        base + timedelta(hours=5, minutes=30),
        end_time=base + timedelta(hours=8),
        status="confirmed", confidence=0.8,
    )

    flagged = find_spoofing_sink_sts_event_ids([spoof_1, spoof_2, real_later])
    assert flagged == {spoof_1.id, spoof_2.id}
    assert real_later.id not in flagged


# ─────────────────────────────────────────────────────────────────────────────
# 2. LIVE DETECTOR TESTS — Simultaneous, Expanding, Orphan & Rolling Sinks
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sts_detector_discards_spoofing_sink_while_detecting_real_sts_and_preserving_positions(monkeypatch):
    """Core integration test: in the same scan tick, a 5-ship GNSS spoofing sink
    generates ZERO STS encounters while a genuine 2-ship offshore STS 30 km away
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
    sess1.execute = AsyncMock(
        side_effect=[
            _scal_res([*spoof_vessels, real_a, real_b]),  # active vessels
            _scal_res([]),                                # ports
            _scal_res([]),                                # active-sink orphan DB check
        ]
    )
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
            _scal_res([*spoof_vessels, real_a_after, real_b_after]),  # active vessels
            _scal_res([]),                 # ports
            _scal_res([]),                 # active-sink orphan DB check
            _scal_res([]),                 # nearby recent STSEvent check (none)
            _scal_res([]),                 # VesselPosition track verification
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
async def test_sts_detector_aborts_in_flight_encounter_and_purges_orphan_when_sink_expands(
    monkeypatch, record_open_meetings
):
    """If pair (A, B) started in _active_encounters at sink P and an earlier sibling row
    persisted 5 min ago at P, and now ships C & D snap onto P:
    - (A, B) is purged from _active_encounters (never persisted), AND
    - the earlier orphaned sibling row at P is deleted from DB."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    v_a = _vessel(511102038, "ORTA", 25.76586, 55.08629, now, imo=9510001)
    v_b = _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, now, imo=9510002)
    pair_key = frozenset({v_a.mmsi, v_b.mmsi})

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

    v_c = _vessel(996626131, "RUDRA SHAKTHI", 25.76590, 55.08625, now)
    v_d = _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, now, imo=9510004)
    orphan_row = _sts_evt(
        750907000, 996626131, 25.76584, 55.08623,
        now - timedelta(minutes=40),
        end_time=now - timedelta(minutes=5),
        confidence=0.2,
    )

    executed = []

    async def fake_exec(stmt):
        executed.append(stmt)
        if len(executed) == 1:
            return _scal_res([v_a, v_b, v_c, v_d])
        if len(executed) == 2:
            return _scal_res([])
        if len(executed) == 3:
            return _scal_res([orphan_row])
        return MagicMock()

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=fake_exec)
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert sts_mod._active_encounters == {}
    _, still_open, together, before, _ = record_open_meetings.await_args.args
    assert (still_open, together, before) == ({}, set(), {pair_key})  # So it is no ongoing transfer any more
    sess.add.assert_not_called()
    assert len(executed) == 4
    assert str(executed[3]).upper().startswith("DELETE FROM STS_EVENTS")
    sess.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_sts_detector_does_not_abort_distant_real_sts_when_vessel_later_hits_spoofing_sink(monkeypatch):
    """If Tankers A and B completed a genuine 3-hour STS at Location X and Tanker A's AIS
    subsequently jumps into a 4-ship spoofing sink 30 km away at Location Y, the genuine
    in-flight encounter at Location X MUST NOT be aborted — it must end and persist cleanly."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    real_a_pair_key = frozenset({629009296, 636022001})
    sts_mod._active_encounters[real_a_pair_key] = {
        "vessel_a_mmsi": 629009296,
        "vessel_b_mmsi": 636022001,
        "start_time": now - timedelta(hours=3),
        "lat": 24.86650,
        "lon": 56.92730,
        "distance_from_port_km": 48.0,
        "va_initial_draft": 14.0,
        "vb_initial_draft": 9.5,
    }

    # Tanker A (629009296) got snapped into a 4-ship spoofing sink ~30 km away at (25.1423, 56.9705)
    a_spoofed = _vessel(629009296, "FAREEDA 5", 25.14230, 56.97050, now, imo=9250001, draft=12.5)
    sink_others = [
        _vessel(271044691, "OTTOMAN COURTESY", 25.14232, 56.97051, now, imo=9410001),
        _vessel(636018206, "KASOS", 25.14228, 56.97049, now, imo=9410002),
        _vessel(636021344, "AFRICA", 25.14229, 56.97052, now, imo=9410003),
    ]
    real_b = _vessel(636022001, "REAL PARTNER", 24.80000, 56.85000, now, imo=9250002, draft=11.0, speed=10.0)

    sess = MagicMock()
    sess.execute = AsyncMock(
        side_effect=[
            _scal_res([a_spoofed, *sink_others, real_b]),  # active vessels
            _scal_res([]),                                 # ports
            _scal_res([]),                                 # active-sink orphan check
            _scal_res([]),                                 # nearby recent STSEvent check at Location X
            _scal_res([]),                                 # VesselPosition track verification
            _one_res(a_spoofed),                           # va lookup
            _one_res(real_b),                              # vb lookup
            _one_res(None),                                # AISGap mmsi_a
            _one_res(None),                                # AISGap mmsi_b
            _one_res(None),                                # existing_sts merge lookup
        ]
    )
    added: list[STSEvent] = []
    sess.add = MagicMock(side_effect=lambda obj: added.append(obj))
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert len(added) == 1
    assert {added[0].vessel_a_mmsi, added[0].vessel_b_mmsi} == {629009296, 636022001}
    assert added[0].status == "confirmed"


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

    vessel_meta = [
        _vessel(750907000, "SHELIF", 25.80, 55.10, now, imo=9102241, speed=11.0),
        _vessel(563180700, "MARINE CHARGE", 25.81, 55.11, now, imo=9510002, speed=11.0),
        _vessel(996626131, "RUDRA SHAKTHI", 25.82, 55.12, now, imo=None, speed=11.0),
    ]
    executed_stmts = []

    async def fake_execute(stmt):
        executed_stmts.append(stmt)
        if len(executed_stmts) == 1:
            return _scal_res([])                 # slow vessels (already separated)
        if len(executed_stmts) == 2:
            return _scal_res([])                 # ports
        if len(executed_stmts) == 3:
            return _scal_res([earlier_sibling])  # nearby recent STSEvent query
        if len(executed_stmts) == 4:
            return _scal_res(vessel_meta)        # extra Vessel metadata lookup for hull-aware dedup
        return MagicMock()                       # DELETE stale sibling STSEvent

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=fake_execute)
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert sts_mod._active_encounters == {}
    sess.add.assert_not_called()
    assert len(executed_stmts) == 5
    assert str(executed_stmts[4]).upper().startswith("DELETE FROM STS_EVENTS")
    sess.commit.assert_awaited_once()


# ─────────────────────────────────────────────────────────────────────────────
# 3. API READ-TIME GUARD, EDGE CASES & AUDIT/CLEANUP TESTS
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_other_recordings")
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
    real_evt = _sts_evt(
        305043000, 636013337, 34.4587, 33.3255,
        now - timedelta(hours=2),
        status="confirmed", confidence=0.7, distance_from_port_km=28.7,
    )

    vessel_meta = [
        SimpleNamespace(mmsi=511102038, name="ORTA", imo=9211664, length=180.0, dwt=45000.0, flag="PW"),
        SimpleNamespace(mmsi=563180700, name="MARINE CHARGE", imo=9102241, length=180.0, dwt=45000.0, flag="SG"),
        SimpleNamespace(mmsi=403738380, name="TWENTY SEVEN", imo=9134361, length=180.0, dwt=45000.0, flag="SA"),
        SimpleNamespace(mmsi=996626131, name="RUDRA SHAKTHI", imo=None, length=180.0, dwt=45000.0, flag=None),
        SimpleNamespace(mmsi=750907000, name="SHELIF", imo=9102242, length=340.0, dwt=150000.0, flag="DZ"),
        SimpleNamespace(mmsi=305043000, name="LOVE", imo=9301111, length=183.0, dwt=46000.0, flag="AG"),
        SimpleNamespace(mmsi=636013337, name="CHEM HELEN", imo=9302222, length=180.0, dwt=45000.0, flag="LR"),
    ]

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _scal_res([*spoof_events, real_evt]),
            _scal_res([]),
            _scal_res(vessel_meta),
        ]
    )

    result = await list_sts_events(status=None, days=30, limit=2, deduplicate=True, db=db)

    assert len(result) == 1
    assert result[0].id == real_evt.id
    assert result[0].vessel_a_name == "LOVE"
    assert result[0].vessel_b_name == "CHEM HELEN"


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_other_recordings")
async def test_list_sts_events_handles_status_filter_dedup_order_and_colocated_self_sts():
    """Verify the API ordering & starvation guarantees:
    1. ?status=confirmed pushes status='confirmed' into SQL (never starved by >500 newer detected rows)
       AND still catches a confirmed spoof row via targeted nearby sibling context.
    2. deduplicate=True does NOT drop a spoofed (A, B) row before spoofing detection runs.
    3. A co-located phantom self-STS (X_real, X_syn) does NOT cause a genuine (X_real, Y) STS to be hidden."""
    now = datetime(2026, 12, 6, 18, 0, 0, tzinfo=timezone.utc)

    ab_later = _sts_evt(111000001, 111000002, 24.8665, 56.9273, now, status="confirmed", confidence=0.7)
    ab_spoof = _sts_evt(111000001, 111000002, 25.14230, 56.97050, now - timedelta(hours=8), status="detected", confidence=0.2)
    bc_spoof_confirmed = _sts_evt(111000002, 111000003, 25.14231, 56.97051, now - timedelta(hours=8), status="confirmed", confidence=0.7)

    xy_real = _sts_evt(750907000, 636019001, 34.4587, 33.3255, now - timedelta(hours=2), status="confirmed", confidence=0.8)
    xx_self = _sts_evt(750907000, 996928383, 34.4587, 33.3255, now - timedelta(hours=2), status="detected", confidence=0.2)

    vessel_meta = [
        SimpleNamespace(mmsi=111000001, name="TANKER A", imo=9100001, length=180.0, dwt=45000.0, flag="LR"),
        SimpleNamespace(mmsi=111000002, name="TANKER B", imo=9100002, length=180.0, dwt=45000.0, flag="LR"),
        SimpleNamespace(mmsi=111000003, name="TANKER C", imo=9100003, length=180.0, dwt=45000.0, flag="LR"),
        SimpleNamespace(mmsi=750907000, name="MT. SHELIF", imo=9102241, length=340.0, dwt=150000.0, flag="DZ"),
        SimpleNamespace(mmsi=996928383, name="SHELIF", imo=None, length=340.0, dwt=150000.0, flag=None),
        SimpleNamespace(mmsi=636019001, name="OCEAN PARTNER", imo=9350001, length=250.0, dwt=110000.0, flag="LR"),
    ]

    executed_sql: list[str] = []

    async def fake_exec(stmt):
        executed_sql.append(str(stmt))
        if len(executed_sql) == 1:
            # Primary SQL query filters status='confirmed' directly -> returns only confirmed rows
            return _scal_res([ab_later, xy_real, bc_spoof_confirmed])
        if len(executed_sql) == 2:
            return _scal_res([])                        # ports
        if len(executed_sql) == 3:
            return _scal_res([ab_spoof, xx_self])       # targeted sibling-context query (any status)
        return _scal_res(vessel_meta)                   # vessel metadata enrichment

    db = MagicMock()
    db.execute = AsyncMock(side_effect=fake_exec)

    result = await list_sts_events(status="confirmed", days=30, limit=10, deduplicate=True, db=db)
    returned_ids = {item.id for item in result}
    assert "sts_events.status =" in executed_sql[0].lower()
    # Verify sibling_context enforces commercial_tanker_filter, excludes dismissed, and upper-bounds start_time
    sib_sql = executed_sql[2].lower()
    assert "left outer join vessels" in sib_sql
    assert "sts_events.status !=" in sib_sql
    assert "sts_events.start_time <=" in sib_sql
    assert returned_ids == {ab_later.id, xy_real.id}
    assert bc_spoof_confirmed.id not in returned_ids
    assert xx_self.id not in returned_ids

    # MapView hot path (?status=detected,ongoing,confirmed) MUST skip sibling_context (only 3 queries!)
    map_sql: list[str] = []

    async def fake_map_exec(stmt):
        map_sql.append(str(stmt))
        if len(map_sql) == 1:
            return _scal_res([ab_later, xy_real, xx_self, bc_spoof_confirmed, ab_spoof])
        if len(map_sql) == 2:
            return _scal_res([])
        return _scal_res(vessel_meta)

    db_map = MagicMock()
    db_map.execute = AsyncMock(side_effect=fake_map_exec)
    map_result = await list_sts_events(
        status="detected,ongoing,confirmed", days=30, limit=50, deduplicate=True, db=db_map
    )
    assert len(map_sql) == 3  # NO 4th sibling_context query on MapView load!
    assert {item.id for item in map_result} == {ab_later.id, xy_real.id}


def test_active_sink_orphan_uses_cluster_timestamps_not_now_scan():
    """Active-sink orphan matching must compare against the sink cluster's actual vessel
    timestamps [min_seen, max_seen], NOT now_scan:
    - A stale 45-min-old silent sink at T-45m MUST NOT delete a genuine STS finishing at T-5m.
    - A delayed sink at T-15m MUST still catch an actual orphan finishing at T-15m."""
    now = datetime(2026, 12, 6, 16, 0, 0, tzinfo=timezone.utc)

    # Case 1: Stale silent sink from 45 min ago vs genuine STS finishing 5 min ago
    stale_time = now - timedelta(minutes=45)
    stale_sink = detect_spoofing_sink_vessels(
        [
            _vessel(511102038, "ORTA", 25.76586, 55.08629, stale_time, imo=9510001),
            _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, stale_time, imo=9510002),
            _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, stale_time, imo=9510003),
        ]
    )
    assert stale_sink.clusters[0].min_seen == stale_time
    assert stale_sink.clusters[0].max_seen == stale_time

    genuine_recent = _sts_evt(
        305043000, 636013337, 25.76587, 55.08625,
        now - timedelta(minutes=25),
        end_time=now - timedelta(minutes=5),
        status="confirmed", confidence=0.8,
    )
    assert find_active_sink_orphan_event_ids([genuine_recent], stale_sink, now) == []

    # Case 2: Delayed sink at T-15m catches actual orphan that ended at T-18m
    delayed_time = now - timedelta(minutes=15)
    delayed_sink = detect_spoofing_sink_vessels(
        [
            _vessel(511102038, "ORTA", 25.76586, 55.08629, delayed_time, imo=9510001),
            _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, delayed_time, imo=9510002),
            _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, delayed_time, imo=9510003),
        ]
    )
    delayed_orphan = _sts_evt(
        750907000, 996626131, 25.76585, 55.08624,
        now - timedelta(minutes=45),
        end_time=now - timedelta(minutes=18),
        confidence=0.2,
    )
    assert find_active_sink_orphan_event_ids([delayed_orphan], delayed_sink, now) == [delayed_orphan.id]


@pytest.mark.asyncio
async def test_active_sink_does_not_delete_genuine_historical_sts_hours_earlier(monkeypatch):
    """If a genuine confirmed STS (A, B) finished 4 hours earlier within 50 m of where a
    3-ship active spoofing sink {C, D, E} later appears, the active sink MUST NOT hard-delete (A, B)."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    sink_vessels = [
        _vessel(511102038, "ORTA", 25.76586, 55.08629, now, imo=9510001),
        _vessel(563180700, "MARINE CHARGE", 25.76586, 55.08624, now, imo=9510002),
        _vessel(403738380, "TWENTY SEVEN", 25.76588, 55.08620, now, imo=9510003),
    ]
    genuine_earlier = _sts_evt(
        305043000, 636013337, 25.76620, 55.08625,  # ~38 m away, finished 4h ago
        now - timedelta(hours=6),
        end_time=now - timedelta(hours=4),
        status="confirmed", confidence=0.8,
    )

    executed = []

    async def fake_exec(stmt):
        executed.append(stmt)
        if len(executed) == 1:
            return _scal_res(sink_vessels)
        if len(executed) == 2:
            return _scal_res([])
        if len(executed) == 3:
            return _scal_res([genuine_earlier])
        return MagicMock()

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=fake_exec)
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    # Only 3 SELECTs (vessels, ports, orphan candidate check) — ZERO DELETE issued!
    assert len(executed) == 3
    assert all(not str(s).upper().startswith("DELETE") for s in executed)


@pytest.mark.asyncio
async def test_berthed_in_port_tankers_do_not_trigger_spoofing_sink_alerts_or_orphan_queries(monkeypatch):
    """4 slow tankers berthed within 40 m inside Rotterdam oil port MUST NOT trigger
    spoofing-sink classification or orphan STSEvent DB queries."""
    sts_mod._active_encounters.clear()
    now = datetime.now(timezone.utc)

    # Rotterdam Europort oil terminal coordinates (curated port + UN/LOCODE)
    berthed_tankers = [
        _vessel(244000001, "EUROPORT 1", 51.95000, 4.13000, now, imo=9600001),
        _vessel(244000002, "EUROPORT 2", 51.95010, 4.13010, now, imo=9600002),
        _vessel(244000003, "EUROPORT 3", 51.95020, 4.13005, now, imo=9600003),
        _vessel(244000004, "EUROPORT 4", 51.95015, 4.13015, now, imo=9600004),
    ]
    rotterdam_port = SimpleNamespace(
        latitude=51.95,
        longitude=4.13,
        berth_geojson=None,
        anchorage_geojson=None,
    )

    executed = []

    async def fake_exec(stmt):
        executed.append(stmt)
        if len(executed) == 1:
            return _scal_res(berthed_tankers)
        return _scal_res([rotterdam_port])

    sess = MagicMock()
    sess.execute = AsyncMock(side_effect=fake_exec)
    sess.add = MagicMock()
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    # Only 2 queries (vessels + ports): NO orphan STSEvent query and NO encounters created!
    assert len(executed) == 2
    assert sts_mod._active_encounters == {}
    sess.add.assert_not_called()


def test_detect_spoofing_sink_vessels_does_not_chain_spatially_or_temporally():
    """Verify detect_spoofing_sink_vessels never transitively chains across space or time:
    1. Two independent pairs at (0 m, 30 m) and (125 m, 155 m) [gap=95 m <= 100 m] stay unflagged.
    2. Three co-located vessels staggered at 0s, 240s, 480s [span=480s > 300s] stay unflagged."""
    now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)

    # Spatial chaining test: 0 m, 30 m, 125 m, 155 m along latitude (1 deg lat ~ 111,195 m)
    deg_per_m = 1.0 / 111_195.0
    spatial_vessels = [
        _vessel(100001001, "PAIR1 A", 25.00000, 56.00000, now, imo=9800001),
        _vessel(100001002, "PAIR1 B", 25.00000 + 30.0 * deg_per_m, 56.00000, now, imo=9800002),
        _vessel(100001003, "PAIR2 C", 25.00000 + 125.0 * deg_per_m, 56.00000, now, imo=9800003),
        _vessel(100001004, "PAIR2 D", 25.00000 + 155.0 * deg_per_m, 56.00000, now, imo=9800004),
    ]
    assert detect_spoofing_sink_vessels(spatial_vessels).sink_mmsis == frozenset()

    # Temporal chaining test: 0s, 240s, 480s -> no single 300s forward window holds all 3 vessels
    temporal_vessels = [
        _vessel(200001001, "TIME A", 25.10000, 56.10000, now, imo=9810001),
        _vessel(200001002, "TIME B", 25.10001, 56.10001, now + timedelta(seconds=240), imo=9810002),
        _vessel(200001003, "TIME C", 25.10002, 56.10002, now + timedelta(seconds=480), imo=9810003),
    ]
    assert detect_spoofing_sink_vessels(temporal_vessels, max_time_delta_s=300).sink_mmsis == frozenset()


@pytest.mark.asyncio
async def test_arctic_high_latitude_antimeridian_naive_datetimes_and_dry_run_cleanup():
    """Verify dynamic grid handling at 75°N (Kara Sea), ±180° dateline circular centroids +
    SQL bbox wraparound, naive/missing end_time datetimes, and cleanup_duplicate_vessels(dry_run=True)."""
    naive_now = datetime(2026, 12, 6, 12, 0, 0)  # intentionally naive

    # 1. Arctic 75°N: 3 tankers 90 m apart along longitude (~0.0031° lon at 75°N)
    arctic_vessels = [
        _vessel(273000001, "YAMAL 1", 75.00000, 72.00000, naive_now, imo=9700001),
        _vessel(273000002, "YAMAL 2", 75.00000, 72.00300, naive_now, imo=9700002),  # ~86 m E
        _vessel(273000003, "YAMAL 3", 75.00000, 72.00150, naive_now, imo=9700003),  # ~43 m E
    ]
    arctic_det = detect_spoofing_sink_vessels(arctic_vessels)
    assert arctic_det.sink_mmsis == frozenset({273000001, 273000002, 273000003})

    # 2. ±180° antimeridian wraparound: circular centroid, is_point_in_sink on both sides, and SQL ranges
    dl_vessels = [
        _vessel(301000001, "SHIP 1", 10.00000, 179.99990, naive_now, imo=9710001, flag="MH"),
        _vessel(301000002, "SHIP 2", 10.00000, -179.99990, naive_now, imo=9710002, flag="MH"),
        _vessel(301000003, "SHIP 3", 10.00000, -179.99995, naive_now, imo=9710003, flag="MH"),
    ]
    dl_det = detect_spoofing_sink_vessels(dl_vessels)
    assert len(dl_det.clusters) == 1
    assert abs(dl_det.clusters[0].center_lon) > 179.99
    assert dl_det.is_point_in_sink(10.00000, 179.99990, 100.0) is True
    assert dl_det.is_point_in_sink(10.00000, -179.99990, 100.0) is True

    ranges = lon_bbox_ranges(179.99990, 0.002)
    assert len(ranges) == 2
    assert any(lo <= -179.99990 <= hi for lo, hi in ranges)
    assert any(lo <= 179.99990 <= hi for lo, hi in ranges)

    dl_1 = _sts_evt(301000001, 301000002, 10.00000, 179.99990, naive_now, omit_end_time=True)
    dl_2 = _sts_evt(301000002, 301000003, 10.00000, -179.99990, naive_now, omit_end_time=True)
    dl_clusters = classify_spoofing_sink_sts_clusters([dl_1, dl_2])
    assert len(dl_clusters) == 1
    assert abs(dl_clusters[0].center_lon) > 179.99
    assert set(dl_clusters[0].event_ids) == {dl_1.id, dl_2.id}

    # 3. cleanup_duplicate_vessels(dry_run=True) reports spoofing STS without issuing DELETE or commit
    aware_now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
    vessels = [
        _vessel(301000001, "SHIP 1", 10.00000, 179.99990, aware_now, imo=9710001, flag="MH"),
        _vessel(301000002, "SHIP 2", 10.00000, -179.99990, aware_now, imo=9710002, flag="MH"),
        _vessel(301000003, "SHIP 3", 10.00000, -179.99995, aware_now, imo=9710003, flag="MH"),
    ]
    executed = []

    async def fake_exec(stmt):
        executed.append(stmt)
        if len(executed) in (1, 2):
            return _scal_res(vessels)
        return _scal_res([dl_1, dl_2])

    db_dry = MagicMock()
    db_dry.begin_nested = MagicMock(side_effect=_nested_cm)
    db_dry.execute = AsyncMock(side_effect=fake_exec)
    db_dry.commit = AsyncMock()

    summary = await cleanup_duplicate_vessels(db_dry, dry_run=True)
    assert summary["deleted_spoofing_sts_count"] == 2
    assert summary["total_resolved"] == 2
    assert len(executed) == 3  # NO DELETE statement executed!
    db_dry.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_audit_and_cleanup_remove_spoofing_sink_sts_while_keeping_real_sts_and_vessels_intact():
    now = datetime(2026, 12, 6, 16, 0, 0, tzinfo=timezone.utc)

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
        if len(executed_cleanup) in (1, 2):
            return _scal_res(vessels)
        if len(executed_cleanup) == 3:
            return _scal_res([spoof_1, spoof_2, spoof_3, real_sts])
        if len(executed_cleanup) == 4:
            return _scal_res([])  # already-retired synthetic MMSIs (none)
        if len(executed_cleanup) == 5:
            return _scal_res([])  # VesselPosition track verification for real_sts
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
    assert any(str(s).upper().startswith("DELETE FROM STS_EVENTS") for s in executed_cleanup)
    db_cleanup.commit.assert_awaited_once()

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
    assert audit_pass["counts"]["bad_mmsi_sts_events"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 4. 2-SHIP GNSS TELEPORT-GHOST VERIFICATION & FULL BAD-MMSI DB PURGE TESTS
# ─────────────────────────────────────────────────────────────────────────────


def _pos(mmsi: int, ts: datetime, lat: float, lon: float, speed: float = 0.1) -> SimpleNamespace:
    return SimpleNamespace(mmsi=mmsi, time=ts, latitude=lat, longitude=lon, speed=speed)


def test_verify_sts_event_tracks_rejects_gnss_teleport_ghosts_and_preserves_genuine_and_dark_sts():
    """Exact live prod cases (MIRANA<->CAMILLA, CRONUS<->ARNAB, PRAGATI<->LOURDAS BAY) MUST be
    rejected by track verification, while genuine offshore STS and dark-fleet sparse-history STS
    are preserved with zero degradation."""
    # 1. Exact MIRANA <-> CAMILLA Dec 4 GNSS teleport ghost at (25.2484, 57.0299)
    t_start = datetime(2026, 12, 4, 15, 29, 30, tzinfo=timezone.utc)
    t_end = datetime(2026, 12, 4, 16, 19, 33, tzinfo=timezone.utc)
    mirana_camilla = _sts_evt(538008784, 990208690, 25.24835, 57.02985, t_start, end_time=t_end)
    mirana_track = [
        _pos(538008784, datetime(2026, 12, 4, 13, 39, 50, tzinfo=timezone.utc), 25.3958, 56.6004, 0.1),
        _pos(538008784, datetime(2026, 12, 4, 14, 3, 14, tzinfo=timezone.utc), 25.3995, 56.5794, 13.8),
        _pos(538008784, datetime(2026, 12, 4, 15, 8, 36, tzinfo=timezone.utc), 25.2484, 57.0299, 0.0),
        _pos(538008784, datetime(2026, 12, 4, 16, 8, 16, tzinfo=timezone.utc), 25.4014, 56.6019, 0.2),
    ]
    camilla_track = [
        _pos(990208690, datetime(2026, 12, 4, 13, 59, 14, tzinfo=timezone.utc), 25.4631, 56.6026, 0.1),
        _pos(990208690, datetime(2026, 12, 4, 15, 8, 36, tzinfo=timezone.utc), 25.2483, 57.0298, 0.0),
        _pos(990208690, datetime(2026, 12, 4, 16, 19, 40, tzinfo=timezone.utc), 25.4627, 56.6025, 0.1),
    ]
    ok, reason = verify_sts_event_tracks(mirana_camilla, mirana_track, camilla_track)
    assert ok is False
    assert reason == "despiked_teleport_fix"

    # 2. Exact CRONUS <-> ARNAB Dec 6 teleport ghost: ARNAB stayed anchored 55 km away
    cronus_arnab = _sts_evt(
        636023785, 993096456, 25.1424, 56.9824,
        datetime(2026, 12, 6, 17, 28, 46, tzinfo=timezone.utc),
        end_time=datetime(2026, 12, 6, 18, 18, 47, tzinfo=timezone.utc),
    )
    cronus_track = [
        _pos(636023785, datetime(2026, 12, 6, 17, 7, 25, tzinfo=timezone.utc), 25.1424, 56.9823, 0.0),
        _pos(636023785, datetime(2026, 12, 6, 19, 1, 27, tzinfo=timezone.utc), 25.3992, 56.5275, 0.1),
    ]
    arnab_track = [
        _pos(993096456, datetime(2026, 12, 6, 15, 46, 9, tzinfo=timezone.utc), 25.3365, 56.4671, 0.6),
        _pos(993096456, datetime(2026, 12, 6, 19, 0, 41, tzinfo=timezone.utc), 25.3373, 56.4667, 0.1),
    ]
    ok2, reason2 = verify_sts_event_tracks(cronus_arnab, cronus_track, arnab_track)
    assert ok2 is False
    assert reason2 == "clean_track_absent_from_sts"

    # 3. Genuine 2-ship offshore STS: both vessels have clean fixes at the STS coordinate -> PRESERVED!
    real_start = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)
    real_end = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)
    real_sts = _sts_evt(305043000, 636013337, 34.4587, 33.3255, real_start, end_time=real_end, status="confirmed", confidence=0.8)
    track_a = [
        _pos(305043000, real_start - timedelta(hours=2), 34.3000, 33.2000, 10.0),
        _pos(305043000, real_start + timedelta(minutes=15), 34.4586, 33.3254, 0.2),
        _pos(305043000, real_end - timedelta(minutes=15), 34.4588, 33.3256, 0.1),
        _pos(305043000, real_end + timedelta(hours=2), 34.6000, 33.4500, 10.5),
    ]
    track_b = [
        _pos(636013337, real_start - timedelta(hours=2), 34.4500, 33.3200, 2.0),
        _pos(636013337, real_start + timedelta(minutes=20), 34.4588, 33.3255, 0.1),
        _pos(636013337, real_end + timedelta(hours=2), 34.4000, 33.2500, 9.0),
    ]
    assert verify_sts_event_tracks(real_sts, track_a, track_b) == (True, "ok")

    # 4. Drifting 30-min-throttled genuine STS (1,100 m from start midpoint at <2 kn) -> PRESERVED!
    drifting_a = [
        _pos(305043000, real_start - timedelta(hours=2), 34.3000, 33.2000, 9.0),
        _pos(305043000, real_start + timedelta(minutes=25), 34.4685, 33.3255, 1.8),  # ~1.09 km N drift
        _pos(305043000, real_end + timedelta(hours=2), 34.6000, 33.4500, 10.0),
    ]
    assert verify_sts_event_tracks(real_sts, drifting_a, track_b) == (True, "ok")

    # 5. Dark-fleet STS: last AIS fix 60 min before start_time (inside 90m pad, outside [start, end]) -> PRESERVED!
    dark_approach_only = [
        _pos(305043000, real_start - timedelta(minutes=60), 34.3500, 33.2500, 10.0),  # 14 km away approaching, then dark
    ]
    assert verify_sts_event_tracks(real_sts, dark_approach_only, []) == (True, "ok")

    # 6. Unrelated glitches weeks later MUST NOT break verification of an earlier genuine STS (track sliced to +/-6h)
    weeks_later_glitches = [
        *track_a,
        _pos(305043000, real_end + timedelta(days=10), 51.9000, 4.2000, 0.1),
        _pos(305043000, real_end + timedelta(days=10, minutes=10), 25.0000, 56.0000, 0.1),
        _pos(305043000, real_end + timedelta(days=10, minutes=20), 51.9000, 4.2000, 0.1),
    ]
    assert verify_sts_event_tracks(real_sts, weeks_later_glitches, track_b) == (True, "ok")


@pytest.mark.asyncio
async def test_sts_detector_discards_two_ship_gnss_teleport_ghost_before_persisting(monkeypatch):
    """End-to-end STSDetector test: a 2-ship GNSS teleport ghost (MIRANA<->CAMILLA) is discarded
    before persistence while a genuine 2-ship STS ending in the same scan persists cleanly."""
    now = datetime.now(timezone.utc)

    # Seed two ended encounters: one GNSS teleport ghost, one genuine STS
    ghost_key = frozenset({538008784, 477223400})
    sts_mod._active_encounters[ghost_key] = {
        "vessel_a_mmsi": 477223400,
        "vessel_b_mmsi": 538008784,
        "start_time": now - timedelta(minutes=55),
        "lat": 25.24835,
        "lon": 57.02985,
        "distance_from_port_km": 67.9,
        "va_initial_draft": None,
        "vb_initial_draft": None,
    }
    real_key = frozenset({305043000, 636013337})
    sts_mod._active_encounters[real_key] = {
        "vessel_a_mmsi": 305043000,
        "vessel_b_mmsi": 636013337,
        "start_time": now - timedelta(hours=3),
        "lat": 34.4587,
        "lon": 33.3255,
        "distance_from_port_km": 28.7,
        "va_initial_draft": 14.0,
        "vb_initial_draft": 9.5,
    }

    # Tracks: ghost vessels bounced 48 km back to Fujairah; real vessels stayed at (34.4587, 33.3255)
    pos_rows = [
        _pos(538008784, now - timedelta(hours=2), 25.3995, 56.5794, 0.2),
        _pos(538008784, now - timedelta(minutes=50), 25.2484, 57.0299, 0.0),
        _pos(538008784, now - timedelta(minutes=5), 25.4014, 56.6019, 0.1),
        _pos(477223400, now - timedelta(hours=2), 25.4631, 56.6026, 0.1),
        _pos(477223400, now - timedelta(minutes=5), 25.4627, 56.6025, 0.1),
        _pos(305043000, now - timedelta(hours=2), 34.4586, 33.3254, 0.2),
        _pos(636013337, now - timedelta(hours=2), 34.4588, 33.3256, 0.1),
    ]
    real_a = _vessel(305043000, "LOVE", 34.60, 33.40, now, imo=9301111, draft=12.5, speed=11.0)
    real_b = _vessel(636013337, "CHEM HELEN", 34.30, 33.20, now, imo=9302222, draft=11.0, speed=11.0)

    sess = MagicMock()
    sess.execute = AsyncMock(
        side_effect=[
            _scal_res([real_a, real_b]),  # active vessels
            _scal_res([]),                # ports
            _scal_res([]),                # nearby recent STSEvent check
            _scal_res([]),                # extra vessels lookup for rolling check
            _scal_res(pos_rows),          # VesselPosition track verification
            _one_res(real_a),             # va lookup (ONLY for real_sts!)
            _one_res(real_b),             # vb lookup
            _one_res(None),               # AISGap a
            _one_res(None),               # AISGap b
            _one_res(None),               # existing_sts merge
        ]
    )
    added: list[STSEvent] = []
    sess.add = MagicMock(side_effect=lambda obj: added.append(obj))
    sess.commit = AsyncMock()
    monkeypatch.setattr(sts_mod, "async_session", lambda: _make_session_ctx(sess))

    await STSDetector().detect()

    assert len(added) == 1
    assert {added[0].vessel_a_mmsi, added[0].vessel_b_mmsi} == {305043000, 636013337}
    assert added[0].status == "confirmed"


@pytest.mark.asyncio
async def test_cleanup_purges_all_downstream_tables_for_bad_mmsis_and_teleport_sts():
    """Verify full bad-MMSI DB purge + audit parity:
    1. verify_vessel_uniqueness catches bad_mmsi_sts_events (retired synthetic CAMILLA 990208690).
    2. cleanup_duplicate_vessels deletes bad-MMSI STS rows, purges all downstream tables
       (AISGap, ChokepointTransit, schedules, state_history, cargo_events, voyage_legs,
       SatelliteDetection.matched_mmsi, uncompressed synthetic VesselPosition), AND removes
       2-ship teleport-ghost STS rows (PRAGATI <-> LOURDAS BAY), while preserving genuine STS."""
    now = datetime.now(timezone.utc)

    mirana = _vessel(538008784, "MIRANA", 25.4376, 56.5301, now, imo=9302607, flag="MH")
    camilla_real = _vessel(477223400, "CAMILLA", 25.4957, 56.5934, now, imo=9254850, flag="HK")
    camilla_retired_syn = SimpleNamespace(
        mmsi=990208690, imo=None, name="CAMILLA", flag="HK", length=228.0, beam=32.0, dwt=70142.0,
        last_lat=None, last_lon=None, last_seen=now - timedelta(days=2), last_speed=0.1,
        last_source="hormuz_now", ship_type=80,
    )
    pragati = _vessel(538013135, "PRAGATI", 25.3792, 56.5760, now, imo=9401111, flag="MH")
    lourdas = _vessel(636026647, "LOURDAS BAY", 25.3332, 56.6394, now, imo=9402222, flag="LR")
    love = _vessel(305043000, "LOVE", 34.4587, 33.3255, now, imo=9515163, flag="AG")
    helen = _vessel(636013337, "CHEM HELEN", 34.4589, 33.3256, now, imo=9235892, flag="LR")

    active_vessels = [mirana, camilla_real, pragati, lourdas, love, helen]

    bad_mmsi_sts = _sts_evt(538008784, 990208690, 25.2484, 57.0299, now - timedelta(days=2), confidence=0.5)
    teleport_sts = _sts_evt(538013135, 636026647, 25.1516, 56.9761, now - timedelta(hours=12), confidence=0.5)
    real_sts = _sts_evt(305043000, 636013337, 34.4587, 33.3255, now - timedelta(hours=6), status="confirmed", confidence=0.8)

    # 1. verify_vessel_uniqueness catches bad_mmsi_sts_events (FAIL)
    db_audit = MagicMock()
    db_audit.execute = AsyncMock(
        side_effect=[
            _scal_res(active_vessels),
            _scal_res([bad_mmsi_sts, real_sts]),
            _scal_res([camilla_retired_syn]),  # missing_mmsis lookup
        ]
    )
    audit = await verify_vessel_uniqueness(db_audit, active_within_hours=24)
    assert audit["status"] == "FAIL"
    assert audit["counts"]["bad_mmsi_sts_events"] == 1
    assert audit["bad_mmsi_sts_events"][0]["bad_mmsis"] == [990208690]

    # 2. cleanup_duplicate_vessels purges bad_mmsi_sts, all downstream tables, AND teleport_sts
    pos_rows = [
        _pos(636026647, now - timedelta(hours=14), 25.3332, 56.6394, 0.0),
        _pos(636026647, now - timedelta(hours=12), 25.1423, 56.9705, 0.1),  # 1.17 km off STS!
        _pos(636026647, now - timedelta(hours=10), 25.3332, 56.6394, 0.0),
        _pos(305043000, now - timedelta(hours=6), 34.4586, 33.3254, 0.1),
        _pos(636013337, now - timedelta(hours=6), 34.4588, 33.3256, 0.1),
    ]
    executed_sql: list[str] = []

    async def fake_cleanup(stmt):
        executed_sql.append(str(stmt))
        idx = len(executed_sql)
        if idx in (1, 2):
            return _scal_res(active_vessels)
        if idx == 3:
            return _scal_res([bad_mmsi_sts, teleport_sts, real_sts])
        if idx == 4:
            return _scal_res([camilla_retired_syn])          # missing_mmsis
        if idx == 5:
            return _scal_res([990208690])                    # retired synthetic MMSIs
        if "FROM vessel_positions" in str(stmt):
            return _scal_res(pos_rows)                       # track verification
        return MagicMock(rowcount=1)

    db_clean = MagicMock()
    db_clean.begin_nested = MagicMock(side_effect=_nested_cm)
    db_clean.execute = AsyncMock(side_effect=fake_cleanup)
    db_clean.commit = AsyncMock()

    summary = await cleanup_duplicate_vessels(db_clean, dry_run=False)
    assert summary["deleted_bad_mmsi_sts_count"] == 1
    assert summary["deleted_teleport_sts_count"] == 1
    assert summary["bad_mmsi_downstream_purged"]["ais_gaps_deleted"] == 1
    assert summary["bad_mmsi_downstream_purged"]["chokepoint_transits_deleted"] == 1
    assert summary["bad_mmsi_downstream_purged"]["synthetic_positions_deleted"] == 1
    assert summary["bad_mmsi_downstream_purged"]["satellite_detections_unlinked"] == 1
    assert any("DELETE FROM ais_gaps" in s for s in executed_sql)
    assert any("DELETE FROM chokepoint_transits" in s for s in executed_sql)
    assert any("DELETE FROM vessel_positions" in s for s in executed_sql)
    assert any("DELETE FROM sts_events" in s for s in executed_sql)
    db_clean.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_other_recordings")
async def test_list_sts_events_hides_retired_synthetic_mmsi_events():
    """Read-time defense-in-depth: list_sts_events hides any STS row referencing a retired
    unpositioned synthetic 990M+ vessel while returning genuine STS events."""
    now = datetime(2026, 12, 6, 18, 0, 0, tzinfo=timezone.utc)
    bad_evt = _sts_evt(538008784, 990208690, 25.2484, 57.0299, now, status="detected", confidence=0.5)
    good_evt = _sts_evt(305043000, 636013337, 34.4587, 33.3255, now - timedelta(hours=1), status="confirmed", confidence=0.8)

    vessel_meta = [
        SimpleNamespace(mmsi=538008784, name="MIRANA", imo=9302607, length=274.0, dwt=163250.0, flag="MH", last_lat=25.43, last_lon=56.53),
        SimpleNamespace(mmsi=990208690, name="CAMILLA", imo=None, length=228.0, dwt=70142.0, flag="HK", last_lat=None, last_lon=None),
        SimpleNamespace(mmsi=305043000, name="LOVE", imo=9301111, length=183.0, dwt=46000.0, flag="AG", last_lat=34.45, last_lon=33.32),
        SimpleNamespace(mmsi=636013337, name="CHEM HELEN", imo=9302222, length=180.0, dwt=45000.0, flag="LR", last_lat=34.46, last_lon=33.33),
    ]
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _scal_res([bad_evt, good_evt]),
            _scal_res([]),
            _scal_res(vessel_meta),
        ]
    )
    result = await list_sts_events(status=None, days=30, limit=10, deduplicate=True, db=db)
    assert [item.id for item in result] == [good_evt.id]

