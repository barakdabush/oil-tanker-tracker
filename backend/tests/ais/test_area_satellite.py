"""Compare a spot with satellite pictures: where AIS puts each ship then, and which pictures may be made."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.config import settings
from app.database import get_db
from app.main import app
from app.services import area_satellite as area
from app.services import sentinel1_sar_detector as detector
from app.services import sts_satellite

AT = datetime(2026, 12, 29, 16, 55, tzinfo=timezone.utc)
SPOT = {"lat": 35.87, "lon": 14.77}
PASS = {
    "product_id": "S1D_IW_GRDH_in.SAFE", "mission": "sentinel-1", "satellite": "S1D",
    "acquired_at": AT, "cloud_cover": None,
}


def _row(mmsi, minutes, lat, lon, name="SHIP", newer=None):
    return SimpleNamespace(
        mmsi=mmsi, time=AT + timedelta(minutes=minutes), latitude=lat, longitude=lon, speed=None,
        name=name, superseded_by_mmsi=newer,
    )


async def _get(path, params, rows=()):
    async def _database():
        result = MagicMock()
        result.all.return_value = list(rows)
        yield SimpleNamespace(execute=AsyncMock(return_value=result))

    app.dependency_overrides[get_db] = _database
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            return await client.get(f"/api/satellite/area/{path}", params={**SPOT, **params})
    finally:
        app.dependency_overrides.pop(get_db, None)


async def _ships(rows):
    response = await _get("ships", {"acquired_at": AT.isoformat()}, rows)
    assert response.status_code == 200, response.text
    return {ship["mmsi"]: ship for ship in response.json()["ships"]}


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    sts_satellite._PASSES_CACHE.clear()
    area._AREA_IMAGE_CACHE.clear()
    monkeypatch.setattr(area, "_daily_limit", detector.DailyImageLimit(2))
    monkeypatch.setattr(settings, "SAR_DISK_CACHE_DIR", str(tmp_path))


@pytest.mark.asyncio
async def test_each_ship_says_how_sure_its_place_is():
    ships = await _ships([
        _row(1, -6, 35.8700, 14.7700), _row(1, 20, 35.8705, 14.7703),  # at anchor
        _row(2, -10, 35.8600, 14.7500), _row(2, 30, 35.9000, 14.7900),  # sailing
        _row(3, -50, 35.8800, 14.7800),  # not heard again
    ])
    assert {mmsi: ship["certainty"] for mmsi, ship in ships.items()} == {
        1: "still", 2: "moving", 3: "one_report",
    }
    assert ships[2]["lat"] == pytest.approx(35.87)  # a quarter of the way
    assert ships[2]["after"]["lat"] == 35.9
    assert ships[3]["after"] is None and ships[3]["minutes_to_nearest_report"] == 50


@pytest.mark.asyncio
async def test_a_ship_sailing_through_is_found_and_ships_outside_are_not():
    ships = await _ships([
        _row(1, -30, 35.77, 14.77), _row(1, 30, 35.97, 14.77),  # both reports outside the picture
        _row(2, -5, 35.95, 14.77), _row(2, 5, 35.95, 14.77),
        _row(3, -200, 35.87, 14.77),  # heard too long ago
    ])
    assert list(ships) == [1]


@pytest.mark.asyncio
async def test_a_ship_with_two_mmsis_is_shown_once():
    here = (35.87, 14.77)
    ships = await _ships([_row(1, -5, *here, newer=2), _row(2, 5, *here), _row(3, 5, *here, newer=4)])
    assert set(ships) == {2, 3}


@pytest.mark.asyncio
async def test_passes_give_the_exact_edges_of_the_picture():
    with patch.object(sts_satellite, "search_passes", AsyncMock(return_value=[PASS])) as search:
        body = (await _get("passes", {"lat": 35.8712, "lon": 14.7688})).json()
    south, west, north, east = body["bounds"]
    assert (body["lat"], body["lon"]) == (35.87, 14.77)
    assert (south + north) / 2 == pytest.approx(35.87) and (west + east) / 2 == pytest.approx(14.77)
    assert (north - south) * 111.32 == pytest.approx(2 * area.AREA_RADIUS_KM)
    assert [p["product_id"] for p in body["passes"]] == [PASS["product_id"]]
    start, end = search.await_args.args[2:4]
    assert end - start == timedelta(days=area.SEARCH_DAYS)


@pytest.mark.asyncio
async def test_a_failed_search_is_not_shown_as_no_passes():
    with patch.object(sts_satellite, "search_passes", AsyncMock(side_effect=httpx.ConnectError("x"))):
        body = (await _get("passes", {})).json()
        image = await _get("image", {"product_id": PASS["product_id"]})
    assert body["passes"] == [] and "unavailable" in body["catalog_error"]
    assert image.status_code == 502


@pytest.mark.asyncio
async def test_new_images_have_a_daily_limit_and_stored_ones_are_free():
    passes = [{**PASS, "product_id": f"S1D_{i}.SAFE"} for i in range(3)]
    copernicus = AsyncMock(return_value=httpx.Response(200, content=b"png", request=httpx.Request("POST", "http://t")))

    with (
        patch.object(sts_satellite, "search_passes", AsyncMock(return_value=passes)),
        patch.object(detector.Sentinel1SARDetector, "_get_cdse_token", AsyncMock(return_value="token")),
        patch.object(httpx.AsyncClient, "post", copernicus),
    ):
        codes = [(await _get("image", {"product_id": f"S1D_{i}.SAFE"})).status_code for i in (0, 0, 1, 2, 0)]
        unknown = await _get("image", {"product_id": "S1D_elsewhere.SAFE"})
    assert codes == [200, 200, 200, 429, 200]
    assert copernicus.await_count == 2
    assert unknown.status_code == 404
    asked = copernicus.await_args.kwargs["json"]["input"]["bounds"]["bbox"]
    assert asked == pytest.approx(detector._bbox_4326_to_3857(area.snap_spot(**SPOT).bbox))
