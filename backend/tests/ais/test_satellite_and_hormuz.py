"""Unit tests for hormuz.now live ingestion, Copernicus Sentinel-1 SAR detector, and GFW SAR fetcher."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest

from app.services.gfw_sar_fetcher import parse_gfw_sar_response
from app.services.hormuz_now_ingestion import (
    SYNTHETIC_MMSI_BASE,
    normalize_vessel_name,
    parse_hormuz_snapshot,
    synthetic_mmsi_for_hormuz_id,
)
from app.services.sentinel1_sar_detector import (
    HORMUZ_BBOX,
    HORMUZ_WATER_MASK,
    detect_sar_targets,
)


def test_parse_hormuz_snapshot_filters_tankers_and_computes_timestamp():
    snap_ts = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
    snap_ms = int(snap_ts.timestamp() * 1000)

    payload = {
        "t": snap_ms,
        "n": 4,
        "fields": [
            "id", "name", "lat", "lon", "speed", "course", "heading",
            "category", "length", "flag", "type", "destination", "dwt",
            "ageMin", "commercial", "side",
        ],
        "rows": [
            ["6928383", "SHELIF", 25.7167, 55.086, 11.2, 290, 288, "tanker", 340, "GY", "Crude Oil Tanker", "SHARJAH OPL", 300361, 10, 1, 1],
            ["159094", "GUDRUN MAERSK", 24.5461, 58.2357, 0.5, 299, 6, "cargo", 366, "DK", "Container Ship", "AEKLF", 126591, 5, 1, 2],
            ["9935928", "PLC 021", 25.1756, 55.2039, 0, 104, 0, "pleasure", 20, "AE", "Pleasure Craft", "", 0, 6, 0, 1],
            ["777777", "OLD TANKER", 26.2, 56.4, 0, 0, 0, "tanker", 250, "PA", "Chemical Tanker", "FUJAIRAH", 50000, 500, 1, 2],
        ],
    }

    tankers = parse_hormuz_snapshot(payload)
    assert len(tankers) == 1
    t = tankers[0]
    assert t["ext_id"] == "6928383"
    assert t["name"] == "SHELIF"
    assert t["ship_type"] == 80
    assert t["dwt"] == 300361.0
    assert t["flag"] == "GY"
    # ageMin = 10 -> 11:50 UTC
    assert t["timestamp"] == datetime(2026, 11, 22, 11, 50, 0, tzinfo=timezone.utc)


def test_parse_hormuz_snapshot_excludes_short_harbor_craft():
    snap_ts = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
    snap_ms = int(snap_ts.timestamp() * 1000)

    payload = {
        "t": snap_ms,
        "fields": [
            "id", "name", "lat", "lon", "speed", "course", "heading",
            "category", "length", "flag", "type", "destination", "dwt", "ageMin",
        ],
        "rows": [
            # 21m crew/supply launch misclassified as Tanker -> excluded
            ["3351855", "FOCAL STAR", 25.1675, 56.3781, 9.8, 271, 270, "tanker", 21, "AE", "Tanker", "", 0, 2],
            # 45m harbor bunker barge (660 DWT) -> excluded
            ["5550001", "TRISTAR COURAGE", 25.2, 56.4, 5.0, 90, 90, "tanker", 45, "AE", "Bunkering Tanker", "", 660, 2],
            # 16m swapped AIS length but 3020 DWT commercial coastal tanker -> kept
            ["5550002", "AL KHWAJA", 25.3, 56.5, 8.0, 120, 120, "tanker", 16, "KM", "Oil Tanker", "", 3020, 2],
            # 60m boundary coastal tanker -> kept
            ["5550003", "JASMINA", 25.4, 56.5, 9.0, 180, 180, "tanker", 60, "PA", "Oil Tanker", "", 1074, 2],
            # Unknown length (0) -> kept (never drop on missing metadata)
            ["5550004", "UNKNOWN LEN", 25.5, 56.6, 10.0, 180, 180, "tanker", 0, "PA", "Crude Oil Tanker", "", 0, 2],
        ],
    }

    tankers = parse_hormuz_snapshot(payload)
    names = [t["name"] for t in tankers]
    assert names == ["AL KHWAJA", "JASMINA", "UNKNOWN LEN"]


def test_synthetic_mmsi_and_name_normalization():
    assert normalize_vessel_name("  M/T Gulf-Star 1 ") == "GULFSTAR1"
    assert normalize_vessel_name("MT. SHELIF") == "SHELIF"
    assert normalize_vessel_name("MT RI CHU   !") == "RICHU"
    assert normalize_vessel_name("M.V. PACIFIC") == "PACIFIC"
    assert normalize_vessel_name("ST. HELENA") == "STHELENA"
    assert normalize_vessel_name("MTN STAR") == "MTNSTAR"
    assert normalize_vessel_name("M T PAHAL") == "PAHAL"
    assert normalize_vessel_name("MT AL SHAFFIAH") == "ALSHAFFIAH"
    m1 = synthetic_mmsi_for_hormuz_id("6928383")
    m2 = synthetic_mmsi_for_hormuz_id("6928383")
    assert m1 == m2
    assert SYNTHETIC_MMSI_BASE <= m1 < SYNTHETIC_MMSI_BASE + 10_000_000


@pytest.mark.asyncio
async def test_ingest_hormuz_now_snapshot_matches_real_mmsi_and_synthetic():
    from app.services import ais_ingestion

    ais_ingestion._vessel_name_to_mmsi.clear()
    ais_ingestion._synthetic_name_to_mmsi.clear()
    ais_ingestion._real_mmsi_names.clear()
    ais_ingestion._imo_to_active_mmsi.clear()
    ais_ingestion._known_lengths.clear()
    ais_ingestion._known_beams.clear()
    ais_ingestion._known_dwts.clear()
    ais_ingestion._known_flags.clear()
    ais_ingestion._known_tankers.clear()
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._retire_vessel_mmsis.clear()
    ais_ingestion._last_saved_positions.clear()
    ais_ingestion._last_seen_timestamps.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._last_real_ais_positions.clear()
    ais_ingestion._suspect_positions.clear()
    ais_ingestion._source_stats["hormuz_now"] = {
        "messages_received": 0,
        "tanker_positions": 0,
        "dropped_glitches": 0,
        "last_message_at": None,
    }

    # Register an existing real-MMSI tanker (Guyana MID 750 matching flag GY) in the name index
    ais_ingestion._register_real_vessel_name("SHELIF", 750123456)
    ais_ingestion._known_tankers.add(750123456)

    ts = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
    tankers = [
        {
            "ext_id": "6928383",
            "name": "SHELIF",
            "lat": 26.25,
            "lon": 56.40,
            "speed": 10.5,
            "course": 270.0,
            "heading": 270.0,
            "ship_type": 80,
            "length": 340.0,
            "dwt": 300361.0,
            "flag": "GY",
            "destination": "FUJAIRAH",
            "timestamp": ts,
        },
        {
            "ext_id": "10760411",
            "name": "TSURUGIDAKE",
            "lat": 26.10,
            "lon": 56.55,
            "speed": 0.2,
            "course": 76.0,
            "heading": 143.0,
            "ship_type": 80,
            "length": 339.0,
            "dwt": 309000.0,
            "flag": "PA",
            "destination": "SOHAR",
            "timestamp": ts,
        },
    ]

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot(tankers)

    # SHELIF matched to real MMSI; TSURUGIDAKE got deterministic synthetic MMSI
    assert 750123456 in ais_ingestion._vessel_batch
    expected_syn = synthetic_mmsi_for_hormuz_id("10760411")
    assert expected_syn in ais_ingestion._vessel_batch
    assert ais_ingestion._source_stats["hormuz_now"]["tanker_positions"] == 2
    assert len(ais_ingestion._position_batch) == 2
    assert all(p["source"] == "hormuz_now" for p in ais_ingestion._position_batch)


def test_sentinel1_cfar_detects_tanker_in_hormuz_and_masks_island():
    h, w = 200, 300
    rng = np.random.default_rng(42)
    # Typical calm sea clutter: VH ~ -24 dB (linear ~0.004), VV ~ -16 dB (linear ~0.025)
    vh = np.clip(rng.normal(0.004, 0.0008, size=(h, w)), 1e-5, 0.02).astype(np.float32)
    vv = np.clip(rng.normal(0.025, 0.004, size=(h, w)), 1e-5, 0.1).astype(np.float32)
    mask = np.ones((h, w), dtype=np.float32)

    min_lon, min_lat, max_lon, max_lat = HORMUZ_BBOX

    def latlon_to_yx(lat: float, lon: float) -> tuple[int, int]:
        y = int((max_lat - lat) / (max_lat - min_lat) * h)
        x = int((lon - min_lon) / (max_lon - min_lon) * w)
        return y, x

    # Inject a bright oil tanker target in open water of Strait of Hormuz (26.35°N, 56.55°E)
    ty, tx = latlon_to_yx(26.35, 56.55)
    vh[ty - 1 : ty + 2, tx - 1 : tx + 2] = 0.25  # ~ -6 dB
    vv[ty - 1 : ty + 2, tx - 1 : tx + 2] = 0.80  # ~ -1 dB

    # Inject a bright target on Qeshm Island (26.78°N, 55.85°E) — should be masked out!
    iy, ix = latlon_to_yx(26.78, 55.85)
    vh[iy - 1 : iy + 2, ix - 1 : ix + 2] = 0.40
    vv[iy - 1 : iy + 2, ix - 1 : ix + 2] = 0.90

    detections = detect_sar_targets(vv, vh, mask, HORMUZ_BBOX, water_mask=HORMUZ_WATER_MASK)
    assert len(detections) == 1
    det = detections[0]
    assert abs(det["latitude"] - 26.35) < 0.03
    assert abs(det["longitude"] - 56.55) < 0.03
    assert det["radar_strength_db"] > -10.0
    assert det["estimated_length_m"] > 100.0


def test_parse_gfw_sar_response():
    payload = {
        "total": 1,
        "entries": [
            {
                "public-global-sar-presence:v3.0": [
                    {"date": "2026-11-15 02:00", "detections": 2, "lat": 26.31, "lon": 56.48},
                    {"date": "2026-11-15 02:00", "detections": 1, "lat": 25.92, "lon": 56.71},
                ]
            }
        ],
    }
    rows = parse_gfw_sar_response(payload, "Strait of Hormuz", is_dark=True)
    assert len(rows) == 2
    assert rows[0]["source"] == "gfw_sar"
    assert rows[0]["is_dark"] is True
    assert rows[0]["detection_count"] == 2
    assert rows[0]["chokepoint_name"] == "Strait of Hormuz"
    assert rows[0]["detected_at"] == datetime(2026, 11, 15, 2, 0, tzinfo=timezone.utc)
    assert rows[0]["dedup_key"] != rows[1]["dedup_key"]


def test_sentinel1_adjacent_slices_share_dedup_key():
    from app.services.sentinel1_sar_detector import _make_dedup_key

    t1 = datetime(2026, 11, 23, 14, 24, 15, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 23, 14, 24, 40, tzinfo=timezone.utc)
    t_next_day = datetime(2026, 11, 24, 14, 24, 40, tzinfo=timezone.utc)

    k1 = _make_dedup_key("copernicus_s1", t1, 25.7156, 55.0925)
    k2 = _make_dedup_key("copernicus_s1", t2, 25.7156, 55.0925)
    k3 = _make_dedup_key("copernicus_s1", t_next_day, 25.7156, 55.0925)

    assert k1 == k2
    assert k1 != k3


@pytest.mark.asyncio
async def test_hormuz_poller_backoff_etag_and_recovery_on_503_429_403():
    import asyncio
    import httpx
    from app.services import hormuz_now_ingestion as hni

    valid_payload = {
        "t": int(datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc).timestamp() * 1000),
        "fields": ["id", "name", "lat", "lon", "category", "type", "ageMin"],
        "rows": [["6928383", "SHELIF", 25.7, 55.1, "tanker", "Crude Oil Tanker", 1]],
    }
    req = httpx.Request("GET", "https://hormuz.now/api/snapshot?format=compact")
    responses = [
        httpx.Response(200, json=valid_payload, headers={"ETag": '"v1"'}, request=req),
        httpx.Response(503, text="Service Unavailable", request=req),
        httpx.Response(429, text="Too Many Requests", headers={"Retry-After": "240"}, request=req),
        httpx.Response(403, text="Forbidden", request=req),
        httpx.Response(304, request=req),
    ]
    seen_headers: list[dict] = []
    sleeps: list[float] = []
    ingested: list[list[dict]] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            seen_headers.append(dict(headers or {}))
            if not responses:
                raise asyncio.CancelledError()
            return responses.pop(0)

    async def fake_sleep(delay: float):
        sleeps.append(delay)
        if not responses:
            raise asyncio.CancelledError()

    async def on_snapshot(tankers: list[dict]):
        ingested.append(tankers)

    with (
        patch.object(hni.httpx, "AsyncClient", _FakeClient),
        patch.object(hni.asyncio, "sleep", side_effect=fake_sleep),
        patch.object(hni.random, "uniform", return_value=0.0),
        patch.object(hni.settings, "HORMUZ_NOW_POLL_SECONDS", 60),
    ):
        with pytest.raises(asyncio.CancelledError):
            await hni.poll_hormuz_now_forever(on_snapshot)

    assert len(ingested) == 1
    assert len(seen_headers) == 5
    # First call has no ETag; all subsequent calls retain "v1" across 503/429/403
    assert "If-None-Match" not in seen_headers[0]
    for h in seen_headers[1:]:
        assert h.get("If-None-Match") == '"v1"'

    # Sleeps: normal 60s -> 503 backoff 60s -> 429 Retry-After 240s -> 403 backoff 600s -> 304 reset 60s
    assert sleeps == [60, 60.0, 240.0, float(hni.FORBIDDEN_BACKOFF_SECONDS), 60]


@pytest.mark.asyncio
async def test_hormuz_poller_does_not_poison_etag_on_corrupt_json():
    import asyncio
    import httpx
    from app.services import hormuz_now_ingestion as hni

    req = httpx.Request("GET", "https://hormuz.now/api/snapshot?format=compact")
    responses = [
        httpx.Response(200, content=b"{not-valid-json", headers={"ETag": '"corrupt"'}, request=req),
        httpx.Response(304, request=req),
    ]
    seen_headers: list[dict] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            seen_headers.append(dict(headers or {}))
            return responses.pop(0)

    async def fake_sleep(_delay: float):
        if not responses:
            raise asyncio.CancelledError()

    on_snapshot = AsyncMock()

    with (
        patch.object(hni.httpx, "AsyncClient", _FakeClient),
        patch.object(hni.asyncio, "sleep", side_effect=fake_sleep),
    ):
        with pytest.raises(asyncio.CancelledError):
            await hni.poll_hormuz_now_forever(on_snapshot)

    on_snapshot.assert_not_awaited()
    assert "If-None-Match" not in seen_headers[0]
    assert "If-None-Match" not in seen_headers[1]


@pytest.mark.asyncio
async def test_hormuz_poller_propagates_on_snapshot_internal_errors():
    import httpx
    from app.services import hormuz_now_ingestion as hni

    valid_payload = {
        "t": int(datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc).timestamp() * 1000),
        "fields": ["id", "name", "lat", "lon", "category", "type", "ageMin"],
        "rows": [["6928383", "SHELIF", 25.7, 55.1, "tanker", "Crude Oil Tanker", 1]],
    }
    req = httpx.Request("GET", "https://hormuz.now/api/snapshot?format=compact")

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            return httpx.Response(200, json=valid_payload, headers={"ETag": '"v1"'}, request=req)

    async def broken_on_snapshot(_tankers):
        raise ValueError("internal pipeline bug")

    with patch.object(hni.httpx, "AsyncClient", _FakeClient):
        with pytest.raises(ValueError, match="internal pipeline bug"):
            await hni.poll_hormuz_now_forever(broken_on_snapshot)


def test_match_targets_to_ais_enforces_one_to_one_nearest_assignment():
    from app.services.sentinel1_sar_detector import match_targets_to_ais

    # Case 1: 1 AIS vessel surrounded by 3 SAR targets within 5 km -> only closest matches
    targets = [
        {"latitude": 26.000, "longitude": 56.000},  # ~1.1 km from vessel
        {"latitude": 26.038, "longitude": 55.940},  # ~0.06 km from vessel (closest)
        {"latitude": 26.020, "longitude": 55.960},  # ~2.8 km from vessel
    ]
    ais = [
        {"mmsi": 352002032, "name": "INTAN GLORY", "lat": 26.0382, "lon": 55.9397, "dt": 120.0},
    ]
    res = match_targets_to_ais(targets, ais, max_radius_km=5.0)
    assert len(res) == 3
    assert res[0][1] is None and res[0][2] is None
    assert res[1][1] is not None and res[1][1]["mmsi"] == 352002032
    assert res[1][2] is not None and res[1][2] < 0.2
    assert res[2][1] is None and res[2][2] is None

    # Case 2: 2 vessels and 2 targets where both vessels are within 5 km of both targets -> 1-to-1
    t2 = [
        {"latitude": 26.000, "longitude": 56.000},
        {"latitude": 26.018, "longitude": 56.000},
    ]
    ais2 = [
        {"mmsi": 111000111, "name": "SHIP A", "lat": 26.001, "lon": 56.000, "dt": 10.0},
        {"mmsi": 222000222, "name": "SHIP B", "lat": 26.017, "lon": 56.000, "dt": 10.0},
    ]
    res2 = match_targets_to_ais(t2, ais2, max_radius_km=5.0)
    assert res2[0][1] is not None and res2[0][1]["mmsi"] == 111000111
    assert res2[1][1] is not None and res2[1][1]["mmsi"] == 222000222


def test_bbox_4326_to_3857_hormuz():
    from app.services.sentinel1_sar_detector import HORMUZ_BBOX, _bbox_4326_to_3857

    x0, y0, x1, y1 = _bbox_4326_to_3857(HORMUZ_BBOX)
    assert x1 > x0
    assert y1 > y0
    aspect = (x1 - x0) / (y1 - y0)
    assert 1.4 < aspect < 1.6


@pytest.mark.asyncio
async def test_fetch_sar_overlay_png_caches_by_scene_id():
    import httpx
    from app.services import sentinel1_sar_detector as s1

    s1._SAR_OVERLAY_CACHE.clear()
    fake_png = b"\x89PNG\r\n\x1a\nFAKE_SAR_OVERLAY"
    posts: list[dict] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            posts.append({"url": url, "headers": dict(headers or {}), "json": json})
            req = httpx.Request("POST", url)
            return httpx.Response(200, content=fake_png, request=req)

    scene_id = "S1C_IW_GRDH_1SDV_TEST_OVERLAY"
    acquired_at = datetime(2026, 11, 29, 14, 24, 20, tzinfo=timezone.utc)

    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok123")),
        patch.object(s1.httpx, "AsyncClient", _FakeClient),
    ):
        out1 = await s1.fetch_sar_overlay_png(scene_id, acquired_at)
        out2 = await s1.fetch_sar_overlay_png(scene_id, acquired_at)

    assert out1 == fake_png
    assert out2 == fake_png
    assert len(posts) == 1
    payload = posts[0]["json"]
    assert payload["input"]["bounds"]["properties"]["crs"] == "http://www.opengis.net/def/crs/EPSG/0/3857"
    assert payload["output"]["responses"][0]["format"]["type"] == "image/png"
    assert posts[0]["headers"].get("Accept") == "image/png"


def test_sentinel1_cfar_survives_thermal_noise_floor_dropouts():
    h, w = 220, 260
    rng = np.random.default_rng(7)
    vh = np.clip(rng.normal(0.004, 0.0007, size=(h, w)), 1e-5, 0.015).astype(np.float32)
    vv = np.clip(rng.normal(0.025, 0.004, size=(h, w)), 1e-5, 0.08).astype(np.float32)
    mask = np.ones((h, w), dtype=np.float32)

    # Inject 5% extreme -60 dB speckle dropouts across calm open ocean
    drop = rng.random((h, w)) < 0.05
    vh[drop] = 1e-6
    vv[drop] = 1e-6

    # Place a -11 dB ship (vh ~ 0.08, vv ~ 0.32) in open Strait of Hormuz (26.35°N, 56.55°E)
    min_lon, min_lat, max_lon, max_lat = HORMUZ_BBOX
    ty = int((max_lat - 26.35) / (max_lat - min_lat) * h)
    tx = int((56.55 - min_lon) / (max_lon - min_lon) * w)
    vh[ty - 1 : ty + 1, tx - 1 : tx + 1] = 0.08
    vv[ty - 1 : ty + 1, tx - 1 : tx + 1] = 0.32

    detections = detect_sar_targets(vv, vh, mask, HORMUZ_BBOX, water_mask=HORMUZ_WATER_MASK)
    assert len(detections) == 1
    assert abs(detections[0]["latitude"] - 26.35) < 0.03
    assert abs(detections[0]["longitude"] - 56.55) < 0.03


def test_sentinel1_cfar_detects_crowded_anchorage_ships():
    h, w = 240, 280
    rng = np.random.default_rng(11)
    vh = np.clip(rng.normal(0.0025, 0.0005, size=(h, w)), 1e-5, 0.008).astype(np.float32)
    vv = np.clip(rng.normal(0.016, 0.003, size=(h, w)), 1e-5, 0.05).astype(np.float32)
    mask = np.ones((h, w), dtype=np.float32)

    # 5 medium/smaller vessels (-18 to -21 dB VH, -11 to -14 dB VV) clustered in Fujairah offshore anchorage
    offsets = [(0, 0), (-12, 8), (10, -10), (14, 12), (-10, -12)]
    base_y, base_x = 185, 190
    for dy, dx in offsets:
        yy, xx = base_y + dy, base_x + dx
        vh[yy : yy + 2, xx : xx + 2] = 0.010  # -20 dB
        vv[yy : yy + 2, xx : xx + 2] = 0.065  # -11.9 dB

    detections = detect_sar_targets(vv, vh, mask, HORMUZ_BBOX, water_mask=None)
    assert len(detections) == 5


def test_sentinel1_cfar_detects_ship_near_bright_radar_landmass():
    h, w = 240, 280
    rng = np.random.default_rng(19)
    vh = np.clip(rng.normal(0.0025, 0.0005, size=(h, w)), 1e-5, 0.008).astype(np.float32)
    vv = np.clip(rng.normal(0.016, 0.003, size=(h, w)), 1e-5, 0.05).astype(np.float32)
    mask = np.ones((h, w), dtype=np.float32)

    # Large coastal mountain wall (>= 60 bright pixels) on left side
    vh[40:140, 20:60] = 0.15  # ~ -8.2 dB
    vv[40:140, 20:60] = 0.50  # ~ -3.0 dB

    # Coastal vessel just 6 pixels offshore from the bright landmass
    vh[90:92, 66:68] = 0.035  # ~ -14.6 dB
    vv[90:92, 66:68] = 0.18   # ~ -7.4 dB

    detections = detect_sar_targets(vv, vh, mask, HORMUZ_BBOX, water_mask=None)
    assert len(detections) == 1


def test_sentinel1_multitemporal_static_mask_filters_fixed_platform_keeps_ship():
    h, w = 220, 260
    rng = np.random.default_rng(23)
    vh = np.clip(rng.normal(0.0025, 0.0005, size=(h, w)), 1e-5, 0.008).astype(np.float32)
    vv = np.clip(rng.normal(0.016, 0.003, size=(h, w)), 1e-5, 0.05).astype(np.float32)
    static_vh = np.full((h, w), 0.002, dtype=np.float32)  # -27 dB calm sea background
    static_vv = np.full((h, w), 0.015, dtype=np.float32)
    mask = np.ones((h, w), dtype=np.float32)

    # Fixed offshore structure / rig: bright in BOTH current pass and static baseline
    vh[100:102, 100:102] = 0.05
    vv[100:102, 100:102] = 0.25
    static_vh[100:102, 100:102] = 0.04
    static_vv[100:102, 100:102] = 0.20

    # Moving ship: bright ONLY in current pass (empty water -27 dB in static baseline)
    vh[140:142, 160:162] = 0.04
    vv[140:142, 160:162] = 0.18

    detections = detect_sar_targets(
        vv, vh, mask, HORMUZ_BBOX, water_mask=None, static_vv=static_vv, static_vh=static_vh
    )
    assert len(detections) == 1
    expected_lat = HORMUZ_BBOX[3] - (140.5 / h) * (HORMUZ_BBOX[3] - HORMUZ_BBOX[1])
    assert abs(detections[0]["latitude"] - expected_lat) < 0.03


def test_hormuz_water_mask_includes_khasab_anchorage_and_excludes_musandam_rocks():
    from shapely.geometry import Point

    # 5 Khasab anchorage moving ships must all be inside mask
    khasab_ships = [
        (56.2833, 26.2659),
        (56.2767, 26.2569),
        (56.2900, 26.2569),
        (56.2733, 26.2509),
        (56.2817, 26.2472),
    ]
    for lon, lat in khasab_ships:
        assert HORMUZ_WATER_MASK.contains(Point(lon, lat)), f"Expected Khasab point ({lat}, {lon}) in mask"

    # Land/rock false positives must be excluded
    excluded_pts = [
        (56.4507, 26.2949),  # Musandam rock #1
        (56.3912, 26.2200),  # Musandam land
        (56.1700, 26.2500),  # Al Harf
        (56.1900, 26.2100),  # Qida
        (56.3500, 26.3400),  # Goat Island
        (55.8500, 26.7800),  # Qeshm Island
    ]
    for lon, lat in excluded_pts:
        assert not HORMUZ_WATER_MASK.contains(Point(lon, lat)), f"Expected land/rock ({lat}, {lon}) excluded"


@pytest.mark.asyncio
async def test_fetch_sar_tile_sends_orbit_multitemporal_and_falls_back_to_simple():
    import io
    import httpx
    import tifffile
    from app.services.sentinel1_sar_detector import HORMUZ_BBOX, Sentinel1SARDetector

    detector = Sentinel1SARDetector()
    acq_morning = datetime(2026, 12, 3, 2, 6, 39, tzinfo=timezone.utc)

    arr5 = np.zeros((4, 4, 5), dtype=np.float32)
    buf5 = io.BytesIO()
    tifffile.imwrite(buf5, arr5)

    arr3 = np.ones((4, 4, 3), dtype=np.float32)
    buf3 = io.BytesIO()
    tifffile.imwrite(buf3, arr3)

    posted_payloads: list[dict] = []

    class _MockClientOK:
        async def post(self, url, headers=None, json=None):
            posted_payloads.append(json)
            return httpx.Response(200, content=buf5.getvalue(), request=httpx.Request("POST", url))

    out5 = await detector._fetch_sar_tile(_MockClientOK(), "tok", HORMUZ_BBOX, acq_morning)
    assert out5 is not None and out5.shape == (4, 4, 5)
    mt_filter = posted_payloads[0]["input"]["data"][0]["dataFilter"]
    assert mt_filter["orbitDirection"] == "DESCENDING"
    assert mt_filter["mosaickingOrder"] == "mostRecent"
    assert 'mosaicking: "ORBIT"' in posted_payloads[0]["evalscript"]

    # Non-429 error on multi-temporal must fall back cleanly to 3-band single-scene
    fallback_payloads: list[dict] = []

    class _MockClientFallback:
        async def post(self, url, headers=None, json=None):
            fallback_payloads.append(json)
            req = httpx.Request("POST", url)
            if len(fallback_payloads) == 1:
                return httpx.Response(400, text="Bad Request", request=req)
            return httpx.Response(200, content=buf3.getvalue(), request=req)

    acq_afternoon = datetime(2026, 11, 29, 14, 24, 20, tzinfo=timezone.utc)
    out3 = await detector._fetch_sar_tile(_MockClientFallback(), "tok", HORMUZ_BBOX, acq_afternoon)
    assert out3 is not None and out3.shape == (4, 4, 3)
    assert len(fallback_payloads) == 2
    assert fallback_payloads[0]["input"]["data"][0]["dataFilter"]["orbitDirection"] == "ASCENDING"
    assert 'mosaicking: "ORBIT"' not in fallback_payloads[1]["evalscript"]
    assert "secondHighest" in posted_payloads[0]["evalscript"]


@pytest.mark.asyncio
async def test_post_process_tiff_retries_on_429_and_succeeds():
    import io
    import httpx
    import tifffile
    from app.services import sentinel1_sar_detector as s1

    detector = s1.Sentinel1SARDetector()
    arr5 = np.ones((4, 4, 5), dtype=np.float32)
    buf = io.BytesIO()
    tifffile.imwrite(buf, arr5)

    attempts = 0
    sleeps: list[float] = []

    class _RateLimitedClient:
        async def post(self, url, headers=None, json=None):
            nonlocal attempts
            attempts += 1
            req = httpx.Request("POST", url)
            if attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "5000"}, request=req)
            if attempts == 2:
                return httpx.Response(429, headers={"Retry-After": "6"}, request=req)
            return httpx.Response(200, content=buf.getvalue(), request=req)

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    with patch.object(s1.asyncio, "sleep", side_effect=fake_sleep):
        rate_limited, out = await detector._post_process_tiff(_RateLimitedClient(), "tok", {"dummy": True})

    assert rate_limited is False
    assert out is not None and out.shape == (4, 4, 5)
    assert attempts == 3
    assert sleeps == [6.5, 7.5]


@pytest.mark.asyncio
async def test_ingest_hormuz_now_resolves_prefixed_names_and_rejects_cross_ocean_collisions():
    from app.services import ais_ingestion

    ais_ingestion._vessel_name_to_mmsi.clear()
    ais_ingestion._synthetic_name_to_mmsi.clear()
    ais_ingestion._real_mmsi_names.clear()
    ais_ingestion._imo_to_active_mmsi.clear()
    ais_ingestion._known_lengths.clear()
    ais_ingestion._known_beams.clear()
    ais_ingestion._known_dwts.clear()
    ais_ingestion._known_flags.clear()
    ais_ingestion._known_tankers.clear()
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._retire_vessel_mmsis.clear()
    ais_ingestion._last_saved_positions.clear()
    ais_ingestion._last_seen_timestamps.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._last_real_ais_positions.clear()
    ais_ingestion._suspect_positions.clear()
    ais_ingestion._source_stats["hormuz_now"] = {
        "messages_received": 0,
        "tanker_positions": 0,
        "dropped_glitches": 0,
        "last_message_at": None,
    }

    ts = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)

    # 1) MT. SHELIF & MT RI CHU ! should match their real MMSIs via prefix stripping
    ais_ingestion._register_real_vessel_name("MT. SHELIF", 750907000)
    ais_ingestion._known_lengths[750907000] = 340.0
    ais_ingestion._known_tankers.add(750907000)
    ais_ingestion._last_trusted_positions[750907000] = {"lat": 25.7161, "lon": 55.0935, "time": ts}

    ais_ingestion._register_real_vessel_name("MT RI CHU   !", 355201000)
    ais_ingestion._known_lengths[355201000] = 115.0
    ais_ingestion._known_tankers.add(355201000)
    ais_ingestion._last_trusted_positions[355201000] = {"lat": 25.25, "lon": 56.60, "time": ts}

    # 2) Rotterdam ALMIRA (51.87, 4.32) must NOT match Hormuz ALMIRA (25.34, 56.56)
    ais_ingestion._register_real_vessel_name("ALMIRA", 244670433)
    ais_ingestion._known_lengths[244670433] = 110.0
    ais_ingestion._known_tankers.add(244670433)
    ais_ingestion._last_trusted_positions[244670433] = {"lat": 51.87, "lon": 4.32, "time": ts}

    # 3) Two real NILE ships (Singapore vs Hormuz): pick the Hormuz one
    ais_ingestion._register_real_vessel_name("NILE", 314269000)
    ais_ingestion._known_lengths[314269000] = 228.0
    ais_ingestion._known_tankers.add(314269000)
    ais_ingestion._last_trusted_positions[314269000] = {"lat": 1.17, "lon": 103.67, "time": ts}

    ais_ingestion._register_real_vessel_name("NILE", 422123456)
    ais_ingestion._known_lengths[422123456] = 228.0
    ais_ingestion._known_tankers.add(422123456)
    ais_ingestion._last_trusted_positions[422123456] = {"lat": 25.80, "lon": 56.90, "time": ts}

    tankers = [
        {
            "ext_id": "6928383",
            "name": "SHELIF",
            "lat": 25.7161,
            "lon": 55.0935,
            "speed": 0.0,
            "course": 339.0,
            "heading": 339.0,
            "ship_type": 80,
            "length": 340.0,
            "dwt": 300361.0,
            "flag": "GY",
            "destination": "SHARJAH OPL",
            "timestamp": ts,
        },
        {
            "ext_id": "712876",
            "name": "RI CHU",
            "lat": 25.2505,
            "lon": 56.6005,
            "speed": 0.1,
            "course": 120.0,
            "heading": 120.0,
            "ship_type": 80,
            "length": 115.0,
            "dwt": 12000.0,
            "flag": "PA",
            "destination": "FUJAIRAH",
            "timestamp": ts,
        },
        {
            "ext_id": "5555555",
            "name": "ALMIRA",
            "lat": 25.34,
            "lon": 56.56,
            "speed": 0.1,
            "course": 90.0,
            "heading": 90.0,
            "ship_type": 80,
            "length": 110.0,
            "dwt": 11000.0,
            "flag": "KM",
            "destination": "FUJAIRAH",
            "timestamp": ts,
        },
        {
            "ext_id": "6666666",
            "name": "NILE",
            "lat": 25.81,
            "lon": 56.91,
            "speed": 11.2,
            "course": 140.0,
            "heading": 140.0,
            "ship_type": 80,
            "length": 228.0,
            "dwt": 75000.0,
            "flag": "IR",
            "destination": "BANDAR ABBAS",
            "timestamp": ts,
        },
    ]

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot(tankers)

    # SHELIF -> 750907000 (not 996928383)
    assert 750907000 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("6928383") not in ais_ingestion._vessel_batch
    # RI CHU -> 355201000 (not 990712876)
    assert 355201000 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("712876") not in ais_ingestion._vessel_batch
    # Hormuz ALMIRA -> synthetic (did NOT hijack Rotterdam 244670433)
    almira_syn = synthetic_mmsi_for_hormuz_id("5555555")
    assert almira_syn in ais_ingestion._vessel_batch
    assert 244670433 not in ais_ingestion._vessel_batch
    # Hormuz NILE -> Hormuz 422123456 (not Singapore 314269000 or synthetic)
    assert 422123456 in ais_ingestion._vessel_batch
    assert 314269000 not in ais_ingestion._vessel_batch


def test_resolve_hormuz_mmsi_spatial_fallback_and_sts_partner_protection():
    from app.services import ais_ingestion

    ais_ingestion._vessel_name_to_mmsi.clear()
    ais_ingestion._synthetic_name_to_mmsi.clear()
    ais_ingestion._real_mmsi_names.clear()
    ais_ingestion._imo_to_active_mmsi.clear()
    ais_ingestion._known_lengths.clear()
    ais_ingestion._known_beams.clear()
    ais_ingestion._known_dwts.clear()
    ais_ingestion._known_flags.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._last_real_ais_positions.clear()

    ts = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)

    # Unnamed real vessel at (25.50, 56.50), length 250m
    unnamed_mmsi = 477888999
    ais_ingestion._known_lengths[unnamed_mmsi] = 250.0

    # Differently named real vessel performing an STS 30m away at (25.60, 56.60)
    sts_partner_mmsi = 538001234
    ais_ingestion._register_real_vessel_name("NORDIC PRIDE", sts_partner_mmsi)
    ais_ingestion._known_lengths[sts_partner_mmsi] = 250.0

    grid = {
        (2550, 5650): [(unnamed_mmsi, 25.50, 56.50, ts)],
        (2560, 5660): [(sts_partner_mmsi, 25.60, 56.60, ts)],
    }

    # Unnamed real vessel within 150m + compatible length resolves to unnamed_mmsi
    rec_unnamed = {
        "ext_id": "777001",
        "name": "GULF PHANTOM",
        "lat": 25.5003,
        "lon": 56.5003,
        "length": 250.0,
        "timestamp": ts,
    }
    assert ais_ingestion._resolve_hormuz_mmsi(rec_unnamed, grid) == unnamed_mmsi

    # Differently named vessel 30m away (real STS partner!) MUST NOT merge
    rec_sts_partner = {
        "ext_id": "777002",
        "name": "OCEAN QUEEN",
        "lat": 25.6002,
        "lon": 56.6002,
        "length": 250.0,
        "timestamp": ts,
    }
    resolved_partner = ais_ingestion._resolve_hormuz_mmsi(rec_sts_partner, grid)
    assert resolved_partner == synthetic_mmsi_for_hormuz_id("777002")
    assert resolved_partner != sts_partner_mmsi


def test_filter_persistent_static_targets_suppresses_rocks_and_keeps_ships():
    from app.services.sentinel1_sar_detector import filter_persistent_static_targets

    rock = {"latitude": 25.8750, "longitude": 57.3250, "radar_strength_db": 3.5}
    moving_dark = {"latitude": 26.3500, "longitude": 56.5500, "radar_strength_db": -9.0}
    anchored_ais = {"latitude": 26.2500, "longitude": 56.2800, "radar_strength_db": -10.5}
    ais_match = {"mmsi": 636019822, "name": "ANCHORED TANKER"}

    matched_pairs = [
        (rock, None, None),
        (moving_dark, None, None),
        (anchored_ais, ais_match, 0.2),
    ]
    prior_dark_points = [
        ("SCENE_1", 25.8751, 57.3251),  # ~15 m from rock
        ("SCENE_2", 25.8749, 57.3249),  # ~15 m from rock -> 2 distinct prior scenes
        ("SCENE_1", 26.3500, 56.5500),  # only 1 prior scene near moving_dark -> keep
        ("SCENE_1", 26.2500, 56.2800),  # anchored AIS spot -> must never drop AIS-matched
        ("SCENE_2", 26.2501, 56.2801),
    ]

    kept, suppressed = filter_persistent_static_targets(matched_pairs, prior_dark_points)
    assert suppressed == 1
    assert len(kept) == 2
    assert kept[0][0] is moving_dark
    assert kept[1][0] is anchored_ais
    assert kept[1][1] is ais_match


@pytest.mark.asyncio
async def test_sar_overlay_and_chip_processing_options_and_route():
    import httpx
    from app.main import app
    from app.services import sentinel1_sar_detector as s1

    route_paths = {route.path for route in app.routes}
    assert "/api/satellite/chip" in route_paths
    assert "var vhN = vvN" not in s1.SENTINEL1_OVERLAY_EVALSCRIPT

    s1._SAR_OVERLAY_CACHE.clear()
    s1._SAR_CHIP_CACHE.clear()
    fake_png = b"\x89PNG\r\n\x1a\nFAKE_CHIP"
    posts: list[dict] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            posts.append(json)
            req = httpx.Request("POST", url)
            return httpx.Response(200, content=fake_png, request=req)

    scene_id = "S1C_IW_GRDH_CHIP_TEST"
    acquired_at = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)

    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
        patch.object(s1.httpx, "AsyncClient", _FakeClient),
    ):
        ov = await s1.fetch_sar_overlay_png(scene_id, acquired_at)
        chip1 = await s1.fetch_sar_chip_png(scene_id, acquired_at, lat=26.35, lon=56.55, radius_km=2.0)
        chip2 = await s1.fetch_sar_chip_png(scene_id, acquired_at, lat=26.35, lon=56.55, radius_km=2.0)

    assert ov == fake_png
    assert chip1 == fake_png and chip2 == fake_png
    assert len(posts) == 2  # 1 overlay + 1 chip (second chip served from cache)

    ov_proc = posts[0]["input"]["data"][0]["processing"]
    assert ov_proc["orthorectify"] is True
    assert ov_proc["demInstance"] == "COPERNICUS_30"
    assert ov_proc["speckleFilter"] == {"type": "LEE", "windowSizeX": 3, "windowSizeY": 3}

    chip_proc = posts[1]["input"]["data"][0]["processing"]
    assert chip_proc["orthorectify"] is True
    assert chip_proc["demInstance"] == "COPERNICUS_30"
    assert "speckleFilter" not in chip_proc
    assert posts[1]["output"]["width"] == 256
    assert posts[1]["output"]["height"] == 256


@pytest.mark.asyncio
async def test_fetch_sar_tile_uses_90_day_orthorectified_baseline():
    import io
    import httpx
    import tifffile
    from app.services import sentinel1_sar_detector as s1

    detector = s1.Sentinel1SARDetector()
    acq = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)

    arr5 = np.zeros((4, 4, 5), dtype=np.float32)
    buf5 = io.BytesIO()
    tifffile.imwrite(buf5, arr5)

    posted: list[dict] = []

    class _MockClient:
        async def post(self, url, headers=None, json=None):
            posted.append(json)
            return httpx.Response(200, content=buf5.getvalue(), request=httpx.Request("POST", url))

    out = await detector._fetch_sar_tile(_MockClient(), "tok", s1.HORMUZ_BBOX, acq)
    assert out is not None and out.shape == (4, 4, 5)
    data0 = posted[0]["input"]["data"][0]
    assert data0["processing"]["orthorectify"] is True
    assert data0["processing"]["demInstance"] == "COPERNICUS_30"
    t_from = datetime.fromisoformat(data0["dataFilter"]["timeRange"]["from"].replace("Z", "+00:00"))
    assert (acq - t_from).days == s1.MULTITEMPORAL_LOOKBACK_DAYS


def test_hormuz_water_mask_excludes_eastern_iranian_makran_coast_and_keeps_shipping_lanes():
    from shapely.geometry import Point

    # Onshore coastal aquaculture ponds & tidal flats along Iranian Makran coast must be excluded
    onshore_points = [
        (57.20830, 26.10484),  # Sirik coastal aquaculture ponds (verified in live SAR chip)
        (57.25116, 26.16875),  # Coastal flats north of Sirik
        (57.28450, 25.82994),  # Makran shore near Jask approaches
        (57.20000, 26.35000),  # Inland Minab plain
    ]
    for lon, lat in onshore_points:
        assert not HORMUZ_WATER_MASK.contains(Point(lon, lat)), f"Expected onshore ({lat}, {lon}) excluded"

    # Real offshore shipping lane & Gulf of Oman vessels must stay inside the water mask
    offshore_ships = [
        (56.94871, 26.49882),  # AIS-matched VLCC off northern coast
        (57.04320, 26.10329),  # Open-water vessel west of Sirik
        (57.21185, 25.92893),  # Offshore vessel in Gulf of Oman
        (57.39997, 25.70247),  # Offshore vessel south of Jask
        (57.47103, 25.64170),  # Gulf of Oman eastern approach
    ]
    for lon, lat in offshore_ships:
        assert HORMUZ_WATER_MASK.contains(Point(lon, lat)), f"Expected offshore ({lat}, {lon}) inside mask"


@pytest.mark.asyncio
async def test_fetch_sar_chip_retries_on_429_and_succeeds():
    import httpx
    from app.services import sentinel1_sar_detector as s1

    s1._SAR_CHIP_CACHE.clear()
    fake_png = b"\x89PNG\r\n\x1a\nRETRY_OK"
    attempts = 0
    sleeps: list[float] = []

    class _RateLimitedClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            nonlocal attempts
            attempts += 1
            req = httpx.Request("POST", url)
            if attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "1500"}, request=req)
            return httpx.Response(200, content=fake_png, request=req)

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    acq = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)
    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
        patch.object(s1.httpx, "AsyncClient", _RateLimitedClient),
        patch.object(s1.asyncio, "sleep", side_effect=fake_sleep),
    ):
        out = await s1.fetch_sar_chip_png("S1C_RETRY_TEST", acq, lat=26.25, lon=56.28)

    assert out == fake_png
    assert attempts == 2
    assert sleeps == [1.5]


@pytest.mark.asyncio
async def test_sar_tile_route_geometry_processing_and_caching():
    import asyncio
    import math
    import httpx
    from app.main import app
    from app.services import sentinel1_sar_detector as s1

    route_paths = {route.path for route in app.routes}
    assert "/api/satellite/tile/{z}/{x}/{y}.png" in route_paths

    # Compute the exact z=12 slippy tile containing Strait of Hormuz (26.35°N, 56.55°E)
    z_hi = 12
    n_hi = 1 << z_hi
    x_hi = int((56.55 + 180.0) / 360.0 * n_hi)
    lat_rad = math.radians(26.35)
    y_hi = int((1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n_hi)

    assert s1.tile_intersects_bbox(z_hi, x_hi, y_hi) is True
    assert s1.tile_intersects_bbox(z_hi, 0, 0) is False

    z_lo = 8
    n_lo = 1 << z_lo
    x_lo = int((56.55 + 180.0) / 360.0 * n_lo)
    y_lo = int((1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n_lo)
    assert s1.tile_intersects_bbox(z_lo, x_lo, y_lo) is True

    s1._SAR_TILE_CACHE.clear()
    fake_png = b"\x89PNG\r\n\x1a\nTILE_OK"
    posts: list[dict] = []

    class _FakeTileClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            await asyncio.sleep(0.01)
            posts.append(json)
            req = httpx.Request("POST", url)
            return httpx.Response(200, content=fake_png, request=req)

    acq = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)
    scene_id = "S1C_IW_GRDH_TILE_TEST"

    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
        patch.object(s1.httpx, "AsyncClient", _FakeTileClient),
    ):
        # Out-of-bounds tile returns transparent 1x1 PNG without touching CDSE
        oob = await s1.fetch_sar_tile_png(scene_id, acq, z=z_hi, x=0, y=0)
        assert oob == s1.TRANSPARENT_1X1_PNG
        assert len(posts) == 0

        # Concurrent requests for the same high-zoom tile deduplicate to 1 CDSE call
        t1, t2 = await asyncio.gather(
            s1.fetch_sar_tile_png(scene_id, acq, z=z_hi, x=x_hi, y=y_hi),
            s1.fetch_sar_tile_png(scene_id, acq, z=z_hi, x=x_hi, y=y_hi),
        )
        assert t1 == fake_png and t2 == fake_png
        assert len(posts) == 1

        # Subsequent request served from LRU cache
        t3 = await s1.fetch_sar_tile_png(scene_id, acq, z=z_hi, x=x_hi, y=y_hi)
        assert t3 == fake_png
        assert len(posts) == 1

        # Coarse overview tile (z < 10) still uses Lee 3x3 speckle filter
        t_lo = await s1.fetch_sar_tile_png(scene_id, acq, z=z_lo, x=x_lo, y=y_lo)
        assert t_lo == fake_png
        assert len(posts) == 2

    hi_proc = posts[0]["input"]["data"][0]["processing"]
    assert hi_proc["orthorectify"] is True
    assert hi_proc["demInstance"] == "COPERNICUS_30"
    assert hi_proc["upsampling"] == "BILINEAR"
    assert hi_proc["downsampling"] == "BILINEAR"
    assert "speckleFilter" not in hi_proc
    assert posts[0]["output"]["width"] == 512
    assert posts[0]["output"]["height"] == 512
    assert posts[0]["input"]["bounds"]["bbox"] == s1.tile_xyz_to_bbox_3857(z_hi, x_hi, y_hi)

    lo_proc = posts[1]["input"]["data"][0]["processing"]
    assert lo_proc["speckleFilter"] == {"type": "LEE", "windowSizeX": 3, "windowSizeY": 3}


@pytest.mark.asyncio
async def test_cdse_oauth_token_cached_across_requests():
    import httpx
    from app.services import sentinel1_sar_detector as s1

    s1._CDSE_TOKEN_CACHE.update({"client_id": None, "token": None, "expires_at": 0.0, "backoff_until": 0.0})
    calls = 0

    class _TokenClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            nonlocal calls
            calls += 1
            req = httpx.Request("POST", url)
            return httpx.Response(
                200,
                json={"access_token": f"tok-{calls}", "expires_in": 600},
                request=req,
            )

    with (
        patch.object(s1.settings, "CDSE_CLIENT_ID", "cid-test"),
        patch.object(s1.settings, "CDSE_CLIENT_SECRET", "csec-test"),
        patch.object(s1.httpx, "AsyncClient", _TokenClient),
    ):
        det = s1.Sentinel1SARDetector()
        tok1 = await det._get_cdse_token()
        tok2 = await det._get_cdse_token()
        tok3 = await det._get_cdse_token(force_refresh=True)

    assert tok1 == "tok-1"
    assert tok2 == "tok-1"
    assert tok3 == "tok-2"
    assert calls == 2


@pytest.mark.asyncio
async def test_cdse_oauth_503_backs_off_and_png_error_retrieves_future():
    import asyncio
    import gc
    import httpx
    from app.services import sentinel1_sar_detector as s1

    # 1) OAuth 503 sets negative-cache backoff so parallel/immediate tile calls don't spam CDSE
    s1._CDSE_TOKEN_CACHE.update({"client_id": None, "token": None, "expires_at": 0.0, "backoff_until": 0.0})
    token_calls = 0

    class _DownTokenClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            nonlocal token_calls
            token_calls += 1
            req = httpx.Request("POST", url)
            return httpx.Response(503, text="<html><body><h1>503 Service Unavailable</h1></body></html>", request=req)

    with (
        patch.object(s1.settings, "CDSE_CLIENT_ID", "cid-down"),
        patch.object(s1.settings, "CDSE_CLIENT_SECRET", "csec-down"),
        patch.object(s1.httpx, "AsyncClient", _DownTokenClient),
    ):
        det = s1.Sentinel1SARDetector()
        results = await asyncio.gather(
            det._get_cdse_token(),
            det._get_cdse_token(),
            det._get_cdse_token(),
        )
        assert s1.get_cdse_imagery_status() == {"available": False, "reason": "upstream_unavailable"}
    assert results == [None, None, None]
    assert token_calls == 1

    # Reset backoff and verify healthy vs not_configured status
    s1._CDSE_TOKEN_CACHE["backoff_until"] = 0.0
    s1._CDSE_PROCESS_BACKOFF_UNTIL = 0.0
    with (
        patch.object(s1.settings, "SENTINEL1_ENABLED", True),
        patch.object(s1.settings, "CDSE_CLIENT_ID", "cid-ok"),
        patch.object(s1.settings, "CDSE_CLIENT_SECRET", "csec-ok"),
    ):
        assert s1.get_cdse_imagery_status() == {"available": True, "reason": None}
    with patch.object(s1.settings, "CDSE_CLIENT_ID", ""):
        assert s1.get_cdse_imagery_status() == {"available": False, "reason": "not_configured"}

    # 2) Failed PNG request with no waiters must NOT trigger "Future exception was never retrieved"
    s1._SAR_CHIP_CACHE.clear()
    loop = asyncio.get_running_loop()
    loop_errors: list[dict] = []
    prev_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, ctx: loop_errors.append(ctx))

    class _ForbiddenPngClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            req = httpx.Request("POST", url)
            return httpx.Response(403, text="Forbidden", request=req)

    try:
        acq = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)
        with (
            patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
            patch.object(s1.httpx, "AsyncClient", _ForbiddenPngClient),
        ):
            # A 403 means quota exhausted: no raise, no retry, and imagery reports quota_exceeded.
            assert await s1.fetch_sar_chip_png("S1C_FORBIDDEN_TEST", acq, lat=26.25, lon=56.28) is None
            with (
                patch.object(s1.settings, "SENTINEL1_ENABLED", True),
                patch.object(s1.settings, "CDSE_CLIENT_ID", "cid-quota"),
                patch.object(s1.settings, "CDSE_CLIENT_SECRET", "csec-quota"),
            ):
                assert s1.get_cdse_imagery_status() == {"available": False, "reason": "quota_exceeded"}
        s1._set_process_backoff(0.0, "upstream_unavailable")
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(prev_handler)

    assert loop_errors == []










