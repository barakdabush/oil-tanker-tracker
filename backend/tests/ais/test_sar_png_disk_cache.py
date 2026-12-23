"""Rendered SAR map tiles survive restarts on disk, so each image is bought from Copernicus once."""

import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services import sentinel1_sar_detector as s1
from app.services.sar_png_disk_cache import SarPngDiskCache

FAKE_TILE_PNG = b"\x89PNG\r\n\x1a\nFAKE_SAR_TILE"
PASS_TIME = datetime(2026, 11, 29, 14, 24, 20, tzinfo=timezone.utc)
SCENE_ID = "S1C_IW_GRDH_1SDV_DISK_CACHE_TEST"
HORMUZ_TILE = (11, 1344, 867)  # z, x, y of a zoom-11 tile over the strait


class _FakeCdse:
    """Stands in for httpx.AsyncClient against the Process API, counting billed renders."""

    posts: list[dict] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeCdse.posts.append(json)
        return httpx.Response(200, content=FAKE_TILE_PNG, request=httpx.Request("POST", url))


@pytest.fixture
def fake_cdse():
    _FakeCdse.posts = []
    token = AsyncMock(return_value="tok")
    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=token),
        patch.object(s1.httpx, "AsyncClient", _FakeCdse),
    ):
        yield token


@pytest.mark.asyncio
async def test_map_tile_served_from_disk_after_restart_without_copernicus_call(fake_cdse):
    assert s1.tile_intersects_bbox(*HORMUZ_TILE, s1.HORMUZ_BBOX)
    s1._SAR_TILE_CACHE.clear()
    first = await s1.fetch_sar_tile_png(SCENE_ID, PASS_TIME, *HORMUZ_TILE)
    assert first == FAKE_TILE_PNG and len(_FakeCdse.posts) == 1

    s1._SAR_TILE_CACHE.clear()  # what a restart or redeploy does to the in-memory LRU
    fake_cdse.reset_mock()
    after_restart = await s1.fetch_sar_tile_png(SCENE_ID, PASS_TIME, *HORMUZ_TILE)

    assert after_restart == FAKE_TILE_PNG
    assert len(_FakeCdse.posts) == 1  # no second billed render
    fake_cdse.assert_not_awaited()  # not even an OAuth token request


@pytest.mark.asyncio
async def test_different_rendering_options_never_share_a_disk_file(fake_cdse):
    s1._SAR_TILE_CACHE.clear()
    s1._SAR_OVERLAY_CACHE.clear()
    await s1.fetch_sar_tile_png(SCENE_ID, PASS_TIME, *HORMUZ_TILE)
    await s1.fetch_sar_overlay_png(SCENE_ID, PASS_TIME)  # same pass, different bbox/size/speckle
    s1._SAR_TILE_CACHE.clear()
    s1._SAR_OVERLAY_CACHE.clear()
    await s1.fetch_sar_overlay_png(SCENE_ID, PASS_TIME)
    await s1.fetch_sar_tile_png(SCENE_ID, PASS_TIME, *HORMUZ_TILE)

    assert len(_FakeCdse.posts) == 2


@pytest.mark.asyncio
async def test_failed_render_is_not_written_to_disk(isolated_sar_png_disk_cache):
    class _UnavailableCdse(_FakeCdse):
        async def post(self, url, headers=None, json=None):
            return httpx.Response(503, request=httpx.Request("POST", url))

    s1._SAR_TILE_CACHE.clear()
    with (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
        patch.object(s1.httpx, "AsyncClient", _UnavailableCdse),
        patch.object(s1.asyncio, "sleep", new=AsyncMock()),
    ):
        assert await s1.fetch_sar_tile_png(SCENE_ID, PASS_TIME, *HORMUZ_TILE) is None
    s1._CDSE_PROCESS_BACKOFF_UNTIL = 0.0

    assert not list(isolated_sar_png_disk_cache.cache_dir.glob("*/*.png"))


def test_disk_cache_evicts_least_recently_used_past_size_cap(tmp_path):
    cache = SarPngDiskCache(tmp_path, max_bytes=3000)
    for index, key in enumerate(["aa01", "bb02", "cc03"]):
        cache.put(key, b"x" * 1000)
        os.utime(cache._path(key), (1_000_000 + index, 1_000_000 + index))
    assert cache.get("aa01") is not None  # reading makes the oldest file the most recently used

    cache.put("dd04", b"x" * 1000)  # 4000 bytes > 3000 cap: evict down to 2700

    assert cache.get("bb02") is None and cache.get("cc03") is None
    assert cache.get("aa01") is not None and cache.get("dd04") is not None


def test_disk_cache_failures_never_break_rendering(tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    cache = SarPngDiskCache(blocker / "png", max_bytes=10_000)
    cache.put("ab12", FAKE_TILE_PNG)
    assert cache.get("ab12") is None
