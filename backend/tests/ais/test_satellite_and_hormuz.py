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
    assert normalize_vessel_name("  M/T Gulf-Star 1 ") == "MTGULFSTAR1"
    m1 = synthetic_mmsi_for_hormuz_id("6928383")
    m2 = synthetic_mmsi_for_hormuz_id("6928383")
    assert m1 == m2
    assert SYNTHETIC_MMSI_BASE <= m1 < SYNTHETIC_MMSI_BASE + 10_000_000


@pytest.mark.asyncio
async def test_ingest_hormuz_now_snapshot_matches_real_mmsi_and_synthetic():
    from app.services import ais_ingestion

    ais_ingestion._vessel_name_to_mmsi.clear()
    ais_ingestion._known_tankers.clear()
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._last_saved_positions.clear()
    ais_ingestion._last_seen_timestamps.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._suspect_positions.clear()
    ais_ingestion._source_stats["hormuz_now"] = {
        "messages_received": 0,
        "tanker_positions": 0,
        "dropped_glitches": 0,
        "last_message_at": None,
    }

    # Register an existing real-MMSI tanker in the name index
    ais_ingestion._vessel_name_to_mmsi["SHELIF"] = 477123456
    ais_ingestion._known_tankers.add(477123456)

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
    assert 477123456 in ais_ingestion._vessel_batch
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





