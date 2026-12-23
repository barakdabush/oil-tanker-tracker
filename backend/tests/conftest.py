"""Shared pytest fixtures for the backend test suite."""

import pytest

from app.services.sar_png_disk_cache import SarPngDiskCache, set_sar_png_disk_cache


@pytest.fixture(autouse=True)
def isolated_sar_png_disk_cache(tmp_path_factory):
    """Point rendered-PNG disk caching at a fresh temp dir so tests never share or touch real cache files."""
    cache = SarPngDiskCache(tmp_path_factory.mktemp("sar_png_cache"), max_bytes=50 * 1024 * 1024)
    set_sar_png_disk_cache(cache)
    yield cache
    set_sar_png_disk_cache(None)
