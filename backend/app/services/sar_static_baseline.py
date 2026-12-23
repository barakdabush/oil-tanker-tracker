"""Stored Sentinel-1 static-clutter baseline for the Hormuz SAR ship detector.

Rocks, islets, platforms and buoys return a bright radar echo on every pass; ships move.
The detector masks pixels whose *second-highest* backscatter over the prior 90 days is
bright, so a ship seen once in that window never masks itself.

That 90-day mosaic is the most expensive Copernicus request we make: the Sentinel Hub
Process API bills processing units per acquisition inside the time range (~15-30 passes).
It used to be rebuilt for every processed pass. Fixed clutter barely changes, so it is
now built once per (orbit direction, tile) and stored on disk as compressed NumPy arrays,
then reused until it is ``max_age_days`` old.

A baseline is usable for a pass only if its window ended *before* the pass (so the pass
never contributes to its own clutter mask) and at most ``max_age_days`` earlier.
"""

import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

BASELINE_LOOKBACK_DAYS = 90
BASELINE_FILES_KEPT_PER_KEY = 2

BASELINE_EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: [{ bands: ["VV", "VH", "dataMask"] }],
    output: { bands: 2, sampleType: "FLOAT32" },
    mosaicking: "ORBIT"
  };
}
function secondHighest(arr) {
  if (arr.length < 2) return 0;
  arr.sort(function(a, b) { return a - b; });
  return arr[arr.length - 2];
}
function evaluatePixel(samples) {
  var vv = [], vh = [];
  for (var i = 0; i < samples.length; i++) {
    var s = samples[i];
    if (!s || s.dataMask === 0) continue;
    vv.push(s.VV);
    vh.push(s.VH);
  }
  return [secondHighest(vv), secondHighest(vh)];
}
"""


def _as_utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def baseline_window_end(acquired_at: datetime) -> datetime:
    """Midnight UTC of the pass day: the baseline window stops before the pass itself."""
    acq = _as_utc(acquired_at)
    return datetime(acq.year, acq.month, acq.day, tzinfo=timezone.utc)


def baseline_cache_key(
    orbit_direction: str, bbox: tuple[float, float, float, float], width: int, height: int
) -> str:
    """Stable file-name key for one orbit direction + tile footprint + raster size."""
    footprint = ",".join(f"{v:.5f}" for v in bbox) + f":{width}x{height}"
    digest = hashlib.sha1(footprint.encode()).hexdigest()[:12]
    return f"{orbit_direction.lower()}_{digest}"


def build_baseline_payload(
    bbox: tuple[float, float, float, float],
    orbit_direction: str,
    window_end: datetime,
    width: int,
    height: int,
) -> dict:
    """Sentinel Hub Process API request for the 2-band (VV, VH) second-highest 90-day mosaic."""
    window_start = window_end - timedelta(days=BASELINE_LOOKBACK_DAYS)
    return {
        "input": {
            "bounds": {
                "bbox": list(bbox),
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [
                {
                    "type": "sentinel-1-grd",
                    "dataFilter": {
                        "timeRange": {
                            "from": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "to": window_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        "mosaickingOrder": "mostRecent",
                        "acquisitionMode": "IW",
                        "polarization": "DV",
                        "orbitDirection": orbit_direction,
                    },
                    "processing": {
                        "backCoeff": "SIGMA0_ELLIPSOID",
                        "orthorectify": True,
                        "demInstance": "COPERNICUS_30",
                    },
                }
            ],
        },
        "output": {
            "width": width,
            "height": height,
            "responses": [{"identifier": "default", "format": {"type": "image/tiff"}}],
        },
        "evalscript": BASELINE_EVALSCRIPT,
    }


class SarBaselineStore:
    """Directory of ``<key>__<YYYYMMDD window end>.npz`` baselines, a few per key."""

    def __init__(self, cache_dir: Path, max_age_days: int) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_age_days = max(1, int(max_age_days))

    def _stored_files(self, key: str) -> list[tuple[datetime, Path]]:
        if not self.cache_dir.is_dir():
            return []
        stored: list[tuple[datetime, Path]] = []
        for path in self.cache_dir.glob(f"{key}__*.npz"):
            try:
                window_end = datetime.strptime(path.stem.split("__")[-1], "%Y%m%d")
            except ValueError:
                continue
            stored.append((window_end.replace(tzinfo=timezone.utc), path))
        return sorted(stored, key=lambda item: item[0], reverse=True)

    def find(self, key: str, acquired_at: datetime) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """Return (vv, vh) of the newest stored baseline that ended before and near the pass."""
        acq = _as_utc(acquired_at)
        for window_end, path in self._stored_files(key):
            if window_end > acq or acq - window_end > timedelta(days=self.max_age_days):
                continue
            try:
                with np.load(path) as stored:
                    return stored["vv"], stored["vh"]
            except (OSError, ValueError, KeyError) as exc:
                logger.warning(f"Unreadable SAR baseline {path.name} ({exc}); ignoring it.")
        return None

    def save(self, key: str, window_end: datetime, vv: np.ndarray, vh: np.ndarray) -> Optional[Path]:
        """Atomically write a baseline, then drop older ones for the same key. None on disk errors."""
        path = self.cache_dir / f"{key}__{_as_utc(window_end):%Y%m%d}.npz"
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with open(tmp_path, "wb") as fh:
                np.savez_compressed(fh, vv=vv.astype(np.float32), vh=vh.astype(np.float32))
            os.replace(tmp_path, path)
        except OSError as exc:
            logger.warning(f"Could not store SAR baseline {path.name} ({exc}); continuing without cache.")
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        self._prune(key, keep=path)
        return path

    def _prune(self, key: str, keep: Path) -> None:
        """Keep the just-written file plus the newest few per key, so disk use stays bounded."""
        for _window_end, path in self._stored_files(key)[BASELINE_FILES_KEPT_PER_KEY:]:
            if path != keep:
                path.unlink(missing_ok=True)
