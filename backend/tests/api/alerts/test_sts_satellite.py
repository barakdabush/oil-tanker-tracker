"""STS satellite verification: catalogue search, window filtering, chip geometry, endpoints."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.services import sts_satellite as sts

START = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
END = datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)


def _item(name, start, cloud=None):
    item = {"Name": name, "ContentDate": {"Start": start}}
    if cloud is not None:
        item["Attributes"] = [{"Name": "cloudCover", "Value": cloud}]
    return item


def test_catalog_filter_restricts_to_window_point_and_product():
    f1 = sts.build_catalog_filter(sts.MISSION_S1, 26.1, 56.2, START, END)
    assert "SENTINEL-1" in f1 and "_GRD" in f1 and "_IW_" in f1
    assert "ContentDate/Start ge 2026-12-10T01:00:00.000Z" in f1
    assert "ContentDate/Start le 2026-12-11T07:00:00.000Z" in f1
    assert "POINT(56.20000 26.10000)" in f1  # WKT is lon lat
    f2 = sts.build_catalog_filter(sts.MISSION_S2, 26.1, 56.2, START, END)
    assert "SENTINEL-2" in f2 and "MSIL2A" in f2
    with pytest.raises(ValueError):
        sts.build_catalog_filter("landsat", 0, 0, START, END)


def test_parse_keeps_only_acquisitions_inside_sts_window_and_dedupes():
    items = [
        _item("S1A_IW_GRDH_1SDV_before.SAFE", "2026-12-10T00:59:00.000Z"),  # before start
        _item("S1A_IW_GRDH_1SDV_in.SAFE", "2026-12-10T02:10:30.000Z"),
        _item("S1A_IW_GRDH_1SDV_in_dup.SAFE", "2026-12-10T02:10:45.000Z"),  # same pass
        _item("S1C_IW_GRDH_1SDV_after.SAFE", "2026-12-11T07:00:01.000Z"),  # after end
        {"Name": "broken"},
    ]
    out = sts.parse_catalog_items(items, sts.MISSION_S1, START, END)
    assert [p["product_id"] for p in out] == ["S1A_IW_GRDH_1SDV_in.SAFE"]
    assert out[0]["satellite"] == "S1A"
    assert out[0]["cloud_cover"] is None


def test_parse_sentinel2_keeps_least_cloudy_tile_of_one_overpass():
    items = [
        _item("S2B_MSIL2A_x_T40RDQ.SAFE", "2026-12-10T06:48:10.000Z", cloud=40.0),
        _item("S2B_MSIL2A_x_T40RCQ.SAFE", "2026-12-10T06:48:10.000Z", cloud=3.5),
    ]
    out = sts.parse_catalog_items(items, sts.MISSION_S2, START, END)
    assert len(out) == 1
    assert out[0]["product_id"].endswith("T40RCQ.SAFE")
    assert out[0]["cloud_cover"] == 3.5


def test_interpolate_position_between_samples_and_stale_samples():
    at = START + timedelta(minutes=30)
    before = (START, 26.0, 56.0)
    after = (START + timedelta(hours=1), 26.1, 56.2)
    p = sts.interpolate_position(before, after, at)
    assert p["interpolated"] is True
    assert p["lat"] == pytest.approx(26.05)
    assert p["lon"] == pytest.approx(56.1)
    assert p["sample_gap_min"] == 30.0

    only_before = sts.interpolate_position(before, None, at)
    assert only_before["lat"] == 26.0 and only_before["interpolated"] is False

    stale = (START - timedelta(hours=5), 26.0, 56.0)
    assert sts.interpolate_position(stale, None, START) is None


def test_chip_geometry_center_and_marker_fractions():
    bbox = sts.chip_bbox(26.0, 56.0, 1.5)
    x, y = sts.position_in_chip(26.0, 56.0, bbox)
    assert x == pytest.approx(0.5, abs=1e-6)
    assert y == pytest.approx(0.5, abs=2e-3)
    # north-west corner is top-left
    x, y = sts.position_in_chip(bbox[3], bbox[0], bbox)
    assert (x, y) == (pytest.approx(0.0), pytest.approx(0.0))

    a = {"lat": 26.000, "lon": 56.000}
    b = {"lat": 26.002, "lon": 56.002}
    assert sts.chip_center(25.0, 55.0, [a, b]) == (pytest.approx(26.001), pytest.approx(56.001))
    far = {"lat": 26.5, "lon": 56.5}
    assert sts.chip_center(25.0, 55.0, [a, far]) == (25.0, 55.0)
    assert sts.chip_center(None, None, [None, b]) == (26.002, 56.002)
    assert sts.chip_center(None, None, [None, None]) is None


@pytest.mark.asyncio
async def test_search_passes_queries_both_missions():
    calls = []

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None):
            calls.append(params)
            req = httpx.Request("GET", url)
            if "SENTINEL-1" in params["$filter"]:
                body = {"value": [_item("S1A_IW_GRDH_1SDV_a.SAFE", "2026-12-10T14:20:00Z")]}
            else:
                body = {"value": [_item("S2C_MSIL2A_b.SAFE", "2026-12-10T06:50:00Z", cloud=1.0)]}
            return httpx.Response(200, json=body, request=req)

    with patch.object(sts.httpx, "AsyncClient", _FakeClient):
        out = await sts.search_passes(26.0, 56.0, START, END)
    assert len(calls) == 2
    assert [p["mission"] for p in out] == ["sentinel-2", "sentinel-1"]  # chronological


@pytest.mark.asyncio
async def test_fetch_sts_chip_uses_right_collection():
    sts._STS_CHIP_CACHE.clear()
    fetch = AsyncMock(return_value=b"png")
    with patch.object(sts, "_fetch_sar_png", fetch):
        p2 = {"product_id": "S2", "mission": "sentinel-2", "acquired_at": START}
        await sts.fetch_sts_chip_png(p2, 26.0, 56.0, 1.5)
        p1 = {"product_id": "S1", "mission": "sentinel-1", "acquired_at": START}
        await sts.fetch_sts_chip_png(p1, 26.0, 56.0, 1.5)
    assert fetch.await_args_list[0].kwargs["data_type"] == "sentinel-2-l2a"
    assert "B04" in fetch.await_args_list[0].kwargs["evalscript"]
    assert "data_type" not in fetch.await_args_list[1].kwargs  # default sentinel-1-grd


# ─── Endpoints ────────────────────────────────────────────────────────────────

EVENT_ID = uuid.uuid4()


def _event(end=END):
    return SimpleNamespace(
        id=EVENT_ID, status="detected", vessel_a_mmsi=111, vessel_b_mmsi=222,
        start_time=START, end_time=end, lat=26.0, lon=56.0,
    )


class _FakeDB:
    def __init__(self, event):
        self.event = event

    async def get(self, model, key):
        return self.event if key == EVENT_ID else None

    async def execute(self, _query):
        """No ship changed its MMSI, and the event has a single recording."""
        result = MagicMock()
        result.all.return_value = result.scalars.return_value.all.return_value = []
        return result


def _client(event):
    from app.database import get_db
    from app.main import app

    async def _override():
        yield _FakeDB(event)

    app.dependency_overrides[get_db] = _override
    return app, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


RAW = [
    {"product_id": "S1A_IW_GRDH_in.SAFE", "mission": "sentinel-1", "satellite": "S1A",
     "acquired_at": START + timedelta(hours=1, minutes=10), "cloud_cover": None},
]


async def _ais(db, mmsi, at):
    if mmsi == 111:
        return {"lat": 26.0000, "lon": 56.0000, "sample_gap_min": 4.0, "interpolated": True}
    return {"lat": 26.0004, "lon": 56.0004, "sample_gap_min": 9.0, "interpolated": True}


@pytest.mark.asyncio
async def test_passes_endpoint_returns_in_window_passes_with_vessel_markers():
    from app.database import get_db
    sts._PASSES_CACHE.clear()
    app, client = _client(_event())
    try:
        with (
            patch.object(sts, "search_passes", AsyncMock(return_value=RAW)) as search,
            patch.object(sts, "ais_position_at", side_effect=_ais),
        ):
            async with client:
                r = await client.get(f"/api/satellite/sts/{EVENT_ID}/passes")
                r2 = await client.get(f"/api/satellite/sts/{EVENT_ID}/passes")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ongoing"] is False
    assert len(body["passes"]) == 1
    p = body["passes"][0]
    assert p["minutes_after_start"] == 70.0
    assert p["center_lat"] == pytest.approx(26.0002)
    assert {v["role"] for v in p["vessels"]} == {"a", "b"}
    for v in p["vessels"]:
        assert 0.4 < v["x_frac"] < 0.6 and 0.4 < v["y_frac"] < 0.6
    assert r2.status_code == 200
    assert search.await_count == 1  # cached
    args = search.await_args.args
    assert args[2] == START and args[3] == END


@pytest.mark.asyncio
async def test_passes_endpoint_reports_catalog_errors_and_unknown_event():
    from app.database import get_db
    sts._PASSES_CACHE.clear()
    app, client = _client(_event())
    try:
        with patch.object(sts, "search_passes", AsyncMock(side_effect=httpx.ConnectError("x"))):
            async with client:
                r = await client.get(f"/api/satellite/sts/{EVENT_ID}/passes")
                missing = await client.get(f"/api/satellite/sts/{uuid.uuid4()}/passes")
                bad = await client.get("/api/satellite/sts/not-a-uuid/passes")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 200
    assert r.json()["passes"] == [] and "unavailable" in r.json()["catalog_error"]
    assert missing.status_code == 404 and bad.status_code == 404


@pytest.mark.asyncio
async def test_image_endpoint_refuses_products_outside_the_window():
    from app.config import settings
    from app.database import get_db
    sts._PASSES_CACHE.clear()
    app, client = _client(_event())
    try:
        with (
            patch.object(sts, "search_passes", AsyncMock(return_value=RAW)),
            patch.object(sts, "ais_position_at", side_effect=_ais),
            patch.object(sts, "fetch_sts_chip_png", AsyncMock(return_value=b"\x89PNGfake")) as chip,
            patch.object(settings, "CDSE_CLIENT_ID", "id"),
            patch.object(settings, "CDSE_CLIENT_SECRET", "secret"),
            patch.object(settings, "SENTINEL1_ENABLED", True),
        ):
            async with client:
                bad = await client.get(
                    f"/api/satellite/sts/{EVENT_ID}/image", params={"product_id": "S1A_other.SAFE"}
                )
                ok = await client.get(
                    f"/api/satellite/sts/{EVENT_ID}/image", params={"product_id": "S1A_IW_GRDH_in.SAFE"}
                )
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert bad.status_code == 404
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png"
    assert ok.content == b"\x89PNGfake"
    assert chip.await_args.args[1] == pytest.approx(26.0002)


# ─── Nearest pass before / after the window ───────────────────────────────────


def _fake_catalog(responses, calls):
    """AsyncClient stand-in: ``responses(params)`` -> list of OData items."""

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None):
            calls.append(params)
            return httpx.Response(
                200, json={"value": responses(params)}, request=httpx.Request("GET", url)
            )

    return _FakeClient


@pytest.mark.asyncio
async def test_search_nearby_picks_closest_pass_each_side_per_mission():
    calls = []

    def responses(params):
        f = params["$filter"]
        if "SENTINEL-1" in f:
            return [
                _item("S1A_IW_GRDH_far_before.SAFE", "2026-12-09T02:10:00Z"),
                _item("S1A_IW_GRDH_near_before.SAFE", "2026-12-09T14:20:00Z"),
                _item("S1A_IW_GRDH_near_after.SAFE", "2026-12-11T14:20:00Z"),
                _item("S1A_IW_GRDH_far_after.SAFE", "2026-12-12T02:10:00Z"),
            ]
        return []

    with patch.object(sts.httpx, "AsyncClient", _fake_catalog(responses, calls)):
        out = await sts.search_nearby_passes(
            26.0, 56.0, START, END, days=3, now=END + timedelta(days=10)
        )
    assert [(p["product_id"], p["relation"]) for p in out] == [
        ("S1A_IW_GRDH_near_before.SAFE", "before"),
        ("S1A_IW_GRDH_near_after.SAFE", "after"),
    ]
    before_q = [c for c in calls if "desc" in c["$orderby"]]
    assert before_q and "le 2026-12-10T00:59:59.000Z" in before_q[0]["$filter"]
    assert "ge 2026-12-07T01:00:00.000Z" in before_q[0]["$filter"]
    assert len(calls) == 4  # before + after for S1 and S2


@pytest.mark.asyncio
async def test_search_nearby_has_no_after_pass_while_ongoing_or_in_the_future():
    calls = []
    with patch.object(sts.httpx, "AsyncClient", _fake_catalog(lambda p: [], calls)):
        await sts.search_nearby_passes(26.0, 56.0, START, END, days=3, ongoing=True)
    assert all("desc" in c["$orderby"] for c in calls)
    calls.clear()
    with patch.object(sts.httpx, "AsyncClient", _fake_catalog(lambda p: [], calls)):
        await sts.search_nearby_passes(26.0, 56.0, START, END, days=3, now=END)
    assert all("desc" in c["$orderby"] for c in calls)


NEARBY_RAW = [
    {"product_id": "S1A_IW_GRDH_before.SAFE", "mission": "sentinel-1", "satellite": "S1A",
     "acquired_at": START - timedelta(hours=2), "cloud_cover": None, "relation": "before"},
    {"product_id": "S2B_MSIL2A_after.SAFE", "mission": "sentinel-2", "satellite": "S2B",
     "acquired_at": END + timedelta(minutes=45), "cloud_cover": 2.0, "relation": "after"},
]


@pytest.mark.asyncio
async def test_passes_endpoint_include_nearby_marks_outside_window_passes():
    from app.database import get_db
    sts._PASSES_CACHE.clear()
    app, client = _client(_event())
    try:
        with (
            patch.object(sts, "search_passes", AsyncMock(return_value=[dict(RAW[0], relation="during")])),
            patch.object(sts, "search_nearby_passes", AsyncMock(return_value=NEARBY_RAW)) as nearby,
            patch.object(sts, "ais_position_at", side_effect=_ais),
        ):
            async with client:
                plain = await client.get(f"/api/satellite/sts/{EVENT_ID}/passes")
                r = await client.get(
                    f"/api/satellite/sts/{EVENT_ID}/passes",
                    params={"include_nearby": "true", "nearby_days": 5},
                )
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert [p["relation"] for p in plain.json()["passes"]] == ["during"]
    assert plain.json()["nearby_days"] is None
    body = r.json()
    assert body["nearby_days"] == 5
    assert [(p["relation"], p["in_window"]) for p in body["passes"]] == [
        ("before", False), ("during", True), ("after", False),
    ]
    assert body["passes"][0]["minutes_outside_window"] == 120.0
    assert body["passes"][2]["minutes_outside_window"] == 45.0
    assert body["passes"][1]["minutes_outside_window"] is None
    assert nearby.await_args.kwargs["days"] == 5


@pytest.mark.asyncio
async def test_image_endpoint_serves_nearby_pass_only_when_asked():
    from app.config import settings
    from app.database import get_db
    sts._PASSES_CACHE.clear()
    app, client = _client(_event())
    try:
        with (
            patch.object(sts, "search_passes", AsyncMock(return_value=RAW)),
            patch.object(sts, "search_nearby_passes", AsyncMock(return_value=NEARBY_RAW)),
            patch.object(sts, "ais_position_at", side_effect=_ais),
            patch.object(sts, "fetch_sts_chip_png", AsyncMock(return_value=b"\x89PNGnear")),
            patch.object(settings, "CDSE_CLIENT_ID", "id"),
            patch.object(settings, "CDSE_CLIENT_SECRET", "secret"),
            patch.object(settings, "SENTINEL1_ENABLED", True),
        ):
            async with client:
                url = f"/api/satellite/sts/{EVENT_ID}/image"
                refused = await client.get(url, params={"product_id": "S1A_IW_GRDH_before.SAFE"})
                ok = await client.get(
                    url, params={"product_id": "S1A_IW_GRDH_before.SAFE", "include_nearby": "true"}
                )
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert refused.status_code == 404
    assert ok.status_code == 200 and ok.content == b"\x89PNGnear"
