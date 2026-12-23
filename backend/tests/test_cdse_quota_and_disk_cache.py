from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services import sentinel1_sar_detector as s1

ACQ = datetime(2026, 12, 6, 14, 16, 14, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


class _Client:
    """Fake httpx.AsyncClient returning scripted responses and counting calls."""

    calls = 0
    status = 200
    text = "ok"

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        type(self).calls += 1
        req = httpx.Request("POST", url)
        body = PNG if self.status == 200 else self.text
        if isinstance(body, bytes):
            return httpx.Response(self.status, content=body, request=req)
        return httpx.Response(self.status, text=body, request=req)


@pytest.fixture(autouse=True)
def _reset():
    s1._SAR_CHIP_CACHE.clear()
    s1._set_process_backoff(0.0, "upstream_unavailable")
    _Client.calls, _Client.status, _Client.text = 0, 200, "ok"
    yield
    s1._set_process_backoff(0.0, "upstream_unavailable")


def _patches():
    return (
        patch.object(s1.Sentinel1SARDetector, "_get_cdse_token", new=AsyncMock(return_value="tok")),
        patch.object(s1.httpx, "AsyncClient", _Client),
    )


async def test_403_pauses_imagery_for_an_hour_without_retrying():
    _Client.status, _Client.text = 403, "Insufficient quota"
    p1, p2 = _patches()
    with p1, p2:
        assert await s1.fetch_sar_chip_png("S_QUOTA", ACQ, lat=26.0, lon=56.0) is None
        assert _Client.calls == 1  # no 3x retry
        # While paused, further uncached renders do not reach Copernicus at all
        assert await s1.fetch_sar_chip_png("S_QUOTA", ACQ, lat=26.1, lon=56.1) is None
        assert _Client.calls == 1
    assert s1._CDSE_PROCESS_BACKOFF_UNTIL - s1.time.monotonic() > 3000
    with patch.object(s1.settings, "SENTINEL1_ENABLED", True), \
         patch.object(s1.settings, "CDSE_CLIENT_ID", "id"), \
         patch.object(s1.settings, "CDSE_CLIENT_SECRET", "secret"):
        assert s1.get_cdse_imagery_status() == {"available": False, "reason": "quota_exceeded"}


async def test_disk_cache_survives_memory_cache_loss_and_quota_pause():
    p1, p2 = _patches()
    with p1, p2:
        assert await s1.fetch_sar_chip_png("S_DISK", ACQ, lat=26.0, lon=56.0) == PNG
        assert _Client.calls == 1
        # Simulate a backend restart (memory cache gone) while quota is exhausted
        s1._SAR_CHIP_CACHE.clear()
        s1._set_process_backoff(3600.0, "quota_exceeded")
        assert await s1.fetch_sar_chip_png("S_DISK", ACQ, lat=26.0, lon=56.0) == PNG
        assert _Client.calls == 1  # served from disk, no Copernicus call


async def test_disk_cache_can_be_disabled():
    p1, p2 = _patches()
    with p1, p2, patch.object(s1.settings, "SAR_DISK_CACHE_DIR", ""):
        assert await s1.fetch_sar_chip_png("S_NODISK", ACQ, lat=26.0, lon=56.0) == PNG
        s1._SAR_CHIP_CACHE.clear()
        assert await s1.fetch_sar_chip_png("S_NODISK", ACQ, lat=26.0, lon=56.0) == PNG
        assert _Client.calls == 2


def test_disk_cache_prunes_oldest_files(tmp_path):
    with patch.object(s1.settings, "SAR_DISK_CACHE_DIR", str(tmp_path)), \
         patch.object(s1.settings, "SAR_DISK_CACHE_MAX_MB", 1):
        for i in range(4):
            path = s1._disk_cache_file(f"k{i}", "sentinel-1-grd", 1, 1, 0, "e")
            s1._disk_cache_write(path, b"x" * 400_000)
        remaining = list(tmp_path.glob("*/*.png"))
        assert sum(f.stat().st_size for f in remaining) <= 1024 * 1024
        assert 1 <= len(remaining) < 4
