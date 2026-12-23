"""Size-capped disk cache for rendered Copernicus PNGs (SAR map tiles, overlays, chips).

A rendered image of a past satellite pass never changes, but every render costs Sentinel
Hub processing units and the in-memory LRU is lost on each restart or deploy. This layer
keeps the PNG bytes on the ``sar_cache`` volume so each image is bought from Copernicus once.

Files are named by a hash of the full Process API request (bbox, size, time window,
processing options, evalscript), so changing how an image is rendered never serves a
stale file. Reads refresh the file's mtime; when the total size passes ``max_bytes`` the
least-recently-used files are deleted down to 90 % of the cap.
"""

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Optional

from app.config import settings

logger = logging.getLogger(__name__)

PRUNE_TARGET_FRACTION = 0.9


def png_cache_key(payload: dict) -> str:
    """Stable key for one Process API render request."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class SarPngDiskCache:
    """``<dir>/<2 hex>/<sha256>.png`` files, least-recently-used evicted past ``max_bytes``."""

    def __init__(self, cache_dir: Path, max_bytes: int) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_bytes = max(0, int(max_bytes))
        self._approx_total_bytes: Optional[int] = None

    def _path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.png"

    def get(self, key: str) -> Optional[bytes]:
        path = self._path(key)
        try:
            png_bytes = path.read_bytes()
            os.utime(path)  # mark as recently used for LRU eviction
        except OSError:
            return None
        return png_bytes or None

    def put(self, key: str, png_bytes: bytes) -> None:
        """Atomically store a PNG, then evict old files if over the cap. Disk errors only log."""
        if self.max_bytes <= 0 or not png_bytes:
            return
        path = self._path(key)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_bytes(png_bytes)
            os.replace(tmp_path, path)
        except OSError as exc:
            logger.warning(f"Could not store SAR PNG in disk cache ({exc}); serving from memory only.")
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return

        if self._approx_total_bytes is None:
            self._approx_total_bytes = self._total_bytes()
        else:
            self._approx_total_bytes += len(png_bytes)
        if self._approx_total_bytes > self.max_bytes:
            self._approx_total_bytes = self._evict_least_recently_used()

    def _cached_files(self) -> list[tuple[float, int, Path]]:
        files: list[tuple[float, int, Path]] = []
        for path in self.cache_dir.glob("*/*.png"):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((stat.st_mtime, stat.st_size, path))
        return files

    def _total_bytes(self) -> int:
        return sum(size for _mtime, size, _path in self._cached_files())

    def _evict_least_recently_used(self) -> int:
        """Delete oldest-used files until under 90 % of the cap; return the remaining total."""
        files = sorted(self._cached_files())
        total = sum(size for _mtime, size, _path in files)
        target = int(self.max_bytes * PRUNE_TARGET_FRACTION)
        evicted = 0
        for _mtime, size, path in files:
            if total <= target:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
            evicted += 1
        if evicted:
            logger.info(f"SAR PNG disk cache evicted {evicted} files; now {total / 1e6:.0f} MB.")
        return total


_DISK_CACHE: Optional[SarPngDiskCache] = None


def get_sar_png_disk_cache() -> SarPngDiskCache:
    """Process-wide cache under ``SAR_CACHE_DIR/png`` sized by ``SAR_PNG_CACHE_MAX_MB``."""
    global _DISK_CACHE
    if _DISK_CACHE is None:
        _DISK_CACHE = SarPngDiskCache(
            Path(settings.SAR_CACHE_DIR) / "png", settings.SAR_PNG_CACHE_MAX_MB * 1024 * 1024
        )
    return _DISK_CACHE


def set_sar_png_disk_cache(cache: Optional[SarPngDiskCache]) -> None:
    """Replace the process-wide cache (tests point it at a temporary directory)."""
    global _DISK_CACHE
    _DISK_CACHE = cache
