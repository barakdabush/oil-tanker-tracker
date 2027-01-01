"""Compare a spot with satellite pictures: where AIS puts each ship then, and which pictures may be made."""

import struct
import zlib
from contextlib import contextmanager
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
from app.services.satellite_image_limit import ImageLimitReached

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
    area._blank_images.clear()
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


def _png(pixel, size=3):
    lines = (b"\x00" + bytes(pixel) * size) * size
    chunks = [(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)), (b"IDAT", zlib.compress(lines)), (b"IEND", b"")]
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body)) for kind, body in chunks
    )


SEA, BLANK = _png((3, 9, 20, 235)), _png((0, 0, 0, 0))


@contextmanager
def _copernicus(passes, *images):
    answers = [httpx.Response(200, content=i, request=httpx.Request("POST", "http://t")) for i in images]
    with (
        patch.object(sts_satellite, "search_passes", AsyncMock(return_value=passes)),
        patch.object(detector.Sentinel1SARDetector, "_get_cdse_token", AsyncMock(return_value="token")),
        patch.object(httpx.AsyncClient, "post", AsyncMock(side_effect=answers)) as post,
    ):
        yield post


async def _image(product_id):
    return await _get("image", {"product_id": product_id})


@pytest.mark.asyncio
async def test_new_images_are_limited_and_stored_ones_are_free(monkeypatch):
    count = AsyncMock(side_effect=[None, None, ImageLimitReached("No more this month.")])
    monkeypatch.setattr(area, "count_new_image", count)
    passes = [{**PASS, "product_id": f"S1D_{i}.SAFE"} for i in range(3)]
    with _copernicus(passes, SEA, SEA) as post:
        answers = [await _image(f"S1D_{i}.SAFE") for i in (0, 0, 1, 2)]
        area._AREA_IMAGE_CACHE.clear()  # as after a restart
        answers.append(await _image("S1D_0.SAFE"))
        unknown = await _image("S1D_elsewhere.SAFE")
    assert [a.status_code for a in answers] == [200, 200, 200, 429, 200]
    assert answers[3].json()["detail"] == "No more this month."
    assert post.await_count == 2 and count.await_count == 3
    assert unknown.status_code == 404
    asked = post.await_args.kwargs["json"]["input"]["bounds"]["bbox"]
    assert asked == pytest.approx(detector._bbox_4326_to_3857(area.snap_spot(**SPOT).bbox))


@pytest.mark.asyncio
async def test_a_blank_image_of_a_new_pass_is_replaced_by_the_real_one(monkeypatch):
    monkeypatch.setattr(area, "count_new_image", AsyncMock())
    new_pass = {**PASS, "acquired_at": datetime.now(timezone.utc) - timedelta(days=1)}
    with _copernicus([new_pass], BLANK, SEA) as post:
        first, again = await _image(PASS["product_id"]), await _image(PASS["product_id"])
        assert first.content == again.content == BLANK
        assert first.headers["cache-control"] == "no-store"
        assert post.await_count == 1  # not asked again at once
        area._blank_images = {key: (0.0, png) for key, (_, png) in area._blank_images.items()}  # 6 hours later
        later = await _image(PASS["product_id"])
    assert later.content == SEA and "max-age" in later.headers["cache-control"]


@pytest.mark.asyncio
async def test_a_blank_image_of_an_old_pass_is_stored(monkeypatch):
    monkeypatch.setattr(area, "count_new_image", AsyncMock())
    old_pass = {**PASS, "acquired_at": datetime.now(timezone.utc) - timedelta(days=20)}
    with _copernicus([old_pass], BLANK) as post:
        await _image(PASS["product_id"])
        area._AREA_IMAGE_CACHE.clear()
        assert (await _image(PASS["product_id"])).content == BLANK
    assert post.await_count == 1


def test_only_a_wholly_empty_image_is_blank():
    assert area.is_blank(BLANK) and not area.is_blank(SEA)
