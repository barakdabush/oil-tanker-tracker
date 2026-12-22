"""ESA Copernicus Sentinel-1 SAR ship & dark-vessel detector for the Strait of Hormuz.

Pipeline:
1. Catalog discovery (FREE, no credentials required):
   Queries the public Copernicus Data Space Ecosystem (CDSE) OData Catalog API for
   recent Sentinel-1 IW GRD overpasses intersecting the Strait of Hormuz and records
   them in ``satellite_scenes``.
2. Radar ship extraction (FREE CDSE OAuth credentials: CDSE_CLIENT_ID / CDSE_CLIENT_SECRET):
   Fetches calibrated VV/VH backscatter float32 GeoTIFF tiles via the Sentinel Hub
   Process API, runs a fast O(N) pure-NumPy 2D CFAR bright-target detector masked to
   open water, and cross-matches detections against our AIS database within ±60 min
   to distinguish AIS-matched vessels from dark (AIS-off) vessels.
"""

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import os
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from weakref import WeakKeyDictionary

import httpx
import numpy as np
import tifffile
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from sqlalchemy import and_, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.database import async_session
from app.models.satellite import SatelliteDetection, SatelliteScene
from app.models.vessel import Vessel, VesselPosition
from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

CDSE_CATALOG_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
CDSE_TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
)
CDSE_PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"

# Strait of Hormuz monitoring AOI: (min_lon, min_lat, max_lon, max_lat)
HORMUZ_BBOX = (55.0, 25.5, 57.5, 27.0)
HORMUZ_WKT = "POLYGON((55.0 25.5,57.5 25.5,57.5 27.0,55.0 27.0,55.0 25.5))"

# Open-water shipping corridor in Strait of Hormuz + approaches,
# hugging Musandam anchorage bays (e.g. Khasab) while excluding mainland & rock islets.
_HORMUZ_WATER_POLYGONS = [
    Polygon([
        (55.02, 25.55),
        (55.65, 25.65),
        (55.98, 25.90),
        (56.12, 26.12),
        (56.16, 26.26),   # west of Al Harf / Ras Shaikh Masud
        (56.21, 26.26),   # tip of Ras Shaikh Masud
        (56.24, 26.22),   # Khasab outer anchorage bay
        (56.295, 26.23),  # east side of Khasab anchorage (west of 56.308 headland)
        (56.305, 26.34),  # west of Khor ash Shamm / Goat Island
        (56.37, 26.42),   # north of Goat Island
        (56.46, 26.42),   # north of Musandam coast
        (56.52, 26.32),   # east of Musandam / Umm al Fayyarin
        (56.50, 26.20),
        (56.46, 26.05),
        (56.44, 25.85),
        (56.42, 25.52),
        (57.48, 25.52),
        (57.48, 25.72),   # offshore south of Kuh-e Mobarak / Jask
        (57.26, 25.80),   # offshore west of Makran coast / Jask approaches
        (57.24, 25.86),   # offshore west of Makran shore
        (57.20, 25.98),   # offshore west of southern coastal flats
        (57.15, 26.08),   # offshore west of Sirik coastal aquaculture ponds
        (57.03, 26.26),   # offshore west of Kouhestak coastal flats
        (56.98, 26.44),   # offshore west of Minab delta
        (56.96, 26.58),   # offshore west of northern Iranian coast
        (56.85, 26.64),
        (56.55, 26.72),
        (56.28, 26.68),
        (55.90, 26.52),
        (55.45, 26.38),
        (55.02, 26.30),
        (55.02, 25.55),
    ]).buffer(0),
]

# Major islands & coastal rock clusters inside the corridor to explicitly mask out
_HORMUZ_ISLAND_EXCLUSIONS = [
    Point(55.85, 26.78).buffer(0.18),   # Qeshm Island
    Point(56.36, 26.86).buffer(0.08),   # Larak Island
    Point(56.46, 27.06).buffer(0.08),   # Hormuz Island
    Point(55.88, 26.64).buffer(0.06),   # Hengam Island
    Point(55.30, 26.26).buffer(0.04),   # Greater Tunb
    Point(55.14, 26.24).buffer(0.035),  # Lesser Tunb
    Point(55.03, 25.87).buffer(0.045),  # Abu Musa
    Point(56.51, 26.49).buffer(0.035),  # Quoin Islands
    Point(56.45, 26.36).buffer(0.075),  # Musandam northern tip + Umm al Fayyarin
    Point(56.35, 26.34).buffer(0.04),   # Jazirat al Ghanam (Goat Island)
]

HORMUZ_WATER_MASK = unary_union(_HORMUZ_WATER_POLYGONS).difference(
    unary_union(_HORMUZ_ISLAND_EXCLUSIONS)
)

SENTINEL1_EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: [{ bands: ["VV", "VH", "dataMask"] }],
    output: { bands: 3, sampleType: "FLOAT32" }
  };
}
function evaluatePixel(sample) {
  return [sample.VV, sample.VH, sample.dataMask];
}
"""


def _orbit_direction_for_hormuz(acquired_at: datetime) -> str:
    """Return Sentinel-1 orbit direction for Strait of Hormuz based on UTC overpass hour."""
    utc = acquired_at.astimezone(timezone.utc) if acquired_at.tzinfo else acquired_at.replace(tzinfo=timezone.utc)
    # Morning passes (~02:06-02:15 UTC) are DESCENDING; afternoon passes (~14:16-14:25 UTC) are ASCENDING.
    return "DESCENDING" if utc.hour < 10 else "ASCENDING"


def _build_multitemporal_evalscript(target_date_str: str) -> str:
    """Build Sentinel Hub ORBIT-mosaicked evalscript returning current VV/VH + 2nd-highest prior-pass baseline."""
    safe_date = target_date_str[:10]
    return f"""//VERSION=3
function setup() {{
  return {{
    input: [{{ bands: ["VV", "VH", "dataMask"] }}],
    output: {{ bands: 5, sampleType: "FLOAT32" }},
    mosaicking: "ORBIT"
  }};
}}
function secondHighest(arr) {{
  if (arr.length < 2) return 0;
  arr.sort(function(a, b) {{ return a - b; }});
  return arr[arr.length - 2];
}}
function evaluatePixel(samples, scenes) {{
  var orbits = (scenes && scenes.orbits) ? scenes.orbits : (Array.isArray(scenes) ? scenes : []);
  var curVV = 0, curVH = 0, curMask = 0;
  var priorVV = [], priorVH = [];
  for (var i = 0; i < samples.length; i++) {{
    var s = samples[i];
    if (!s || s.dataMask === 0) continue;
    var o = orbits[i];
    var dStr = o ? String(o.dateFrom || o.date || "").slice(0, 10) : "";
    if (dStr === "{safe_date}") {{
      if (curMask === 0) {{
        curVV = s.VV;
        curVH = s.VH;
        curMask = 1;
      }}
    }} else if (dStr !== "") {{
      priorVV.push(s.VV);
      priorVH.push(s.VH);
    }}
  }}
  if (curMask === 0) return [0, 0, 0, 0, 0];
  return [curVV, curVH, 1, secondHighest(priorVV), secondHighest(priorVH)];
}}
"""

SENTINEL1_OVERLAY_EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: [{ bands: ["VV", "VH", "dataMask"] }],
    output: { bands: 4, sampleType: "UINT8" }
  };
}
function clamp01(v) {
  return v < 0 ? 0 : (v > 1 ? 1 : v);
}
function evaluatePixel(sample) {
  if (sample.dataMask === 0) return [0, 0, 0, 0];
  // Do NOT fall back to VV when VH is 0.0 (CDSE sub-noise calm ocean pixels):
  // keeping sub-noise VH at -60 dB keeps open ocean uniformly dark instead of mottled speckle.
  var vhDb = 10 * Math.log(Math.max(sample.VH, 1e-6)) / Math.LN10;
  var vvDb = 10 * Math.log(Math.max(sample.VV, 1e-6)) / Math.LN10;
  var vhN = clamp01((vhDb + 23.5) / 17.5);
  var vvN = clamp01((vvDb + 16.0) / 16.0);
  // Gamma > 1 suppresses residual sea-wave clutter while letting metallic ship returns blaze bright.
  var ship = Math.pow(vhN, 1.45);
  var surf = Math.pow(vvN, 1.85);
  var r = Math.round(clamp01(0.02 + 0.98 * ship + 0.12 * surf) * 255);
  var g = Math.round(clamp01(0.05 + 0.88 * ship + 0.22 * surf) * 255);
  var b = Math.round(clamp01(0.10 + 0.60 * ship + 0.42 * surf) * 255);
  return [r, g, b, 235];
}
"""

AIS_MATCH_RADIUS_KM = 5.0
AIS_MATCH_WINDOW_MINUTES = 60
MULTITEMPORAL_LOOKBACK_DAYS = 90
PERSISTENT_CLUTTER_RADIUS_KM = 0.25
PERSISTENT_CLUTTER_MIN_PRIOR_SCENES = 2
PERSISTENT_CLUTTER_LOOKBACK_DAYS = 60

_SAR_OVERLAY_CACHE_MAX = 16
_SAR_OVERLAY_CACHE: OrderedDict[str, bytes] = OrderedDict()
_SAR_CHIP_CACHE_MAX = 64
_SAR_CHIP_CACHE: OrderedDict[str, bytes] = OrderedDict()
_SAR_TILE_CACHE_MAX = 256
_SAR_TILE_CACHE: OrderedDict[str, bytes] = OrderedDict()

# 1x1 transparent RGBA PNG returned immediately for out-of-AOI tile requests
TRANSPARENT_1X1_PNG: bytes = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

_CDSE_TOKEN_CACHE: dict[str, object] = {
    "client_id": None,
    "token": None,
    "expires_at": 0.0,
    "backoff_until": 0.0,
}
_CDSE_TOKEN_ERROR_BACKOFF_S = 30.0
_CDSE_PROCESS_BACKOFF_UNTIL: float = 0.0
_CDSE_PROCESS_BACKOFF_REASON: str = "upstream_unavailable"
# HTTP 403 from the Process API means the account is out of processing units (or lost access).
# Retrying only burns requests, so stay quiet for a long time instead of the usual 30 s.
_CDSE_QUOTA_BACKOFF_S = 3600.0
_CDSE_RATE_LIMIT_BACKOFF_S = 60.0
_CDSE_TOKEN_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_CDSE_PNG_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()
_CDSE_IN_FLIGHT: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Future]] = WeakKeyDictionary()
_CDSE_MAX_CONCURRENT_PNG = 4


def get_cdse_imagery_status() -> dict[str, object]:
    """Return live availability of Copernicus CDSE SAR imagery (no external network calls)."""
    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        return {"available": False, "reason": "not_configured"}
    now = time.monotonic()
    token_backoff = float(_CDSE_TOKEN_CACHE.get("backoff_until") or 0.0)
    if token_backoff > now:
        return {"available": False, "reason": "upstream_unavailable"}
    if _CDSE_PROCESS_BACKOFF_UNTIL > now:
        return {"available": False, "reason": _CDSE_PROCESS_BACKOFF_REASON}
    return {"available": True, "reason": None}


def _set_process_backoff(seconds: float, reason: str) -> None:
    """Pause all Process API image rendering for ``seconds`` and remember why (shown in the UI)."""
    global _CDSE_PROCESS_BACKOFF_UNTIL, _CDSE_PROCESS_BACKOFF_REASON
    _CDSE_PROCESS_BACKOFF_UNTIL = time.monotonic() + seconds
    _CDSE_PROCESS_BACKOFF_REASON = reason


def _note_process_forbidden(resp: httpx.Response) -> None:
    """HTTP 403 from the Process API: log Copernicus's own explanation and back off for an hour."""
    snippet = " ".join(resp.text[:300].split())
    logger.error(
        f"CDSE Process API returned 403 (quota exhausted or access denied); pausing imagery "
        f"for {_CDSE_QUOTA_BACKOFF_S / 60:.0f} min. Response: {snippet}"
    )
    _set_process_backoff(_CDSE_QUOTA_BACKOFF_S, "quota_exceeded")


# ─── Persistent PNG cache ──────────────────────────────────────────────────────
# Rendered PNGs are immutable for a given scene and parameters. Keeping them on disk means a
# restart or LRU eviction never spends Copernicus processing units on the same image twice.


def _disk_cache_file(
    cache_key: str, data_type: str, width: int, height: int, speckle_window: int, evalscript: str
) -> Optional["Path"]:
    if not settings.SAR_DISK_CACHE_DIR:
        return None
    digest = hashlib.sha256(
        f"v1|{data_type}|{width}x{height}|{speckle_window}|{cache_key}|{evalscript}".encode()
    ).hexdigest()
    return Path(settings.SAR_DISK_CACHE_DIR) / digest[:2] / f"{digest}.png"


def _disk_cache_read(path: Optional["Path"]) -> Optional[bytes]:
    if path is None:
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def _disk_cache_write(path: Optional["Path"], data: bytes) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        _disk_cache_prune(Path(settings.SAR_DISK_CACHE_DIR))
    except OSError as exc:
        logger.warning(f"SAR disk cache write failed: {exc}")


def _disk_cache_prune(root: Path) -> None:
    """Delete least-recently-written files once the cache exceeds SAR_DISK_CACHE_MAX_MB."""
    limit = settings.SAR_DISK_CACHE_MAX_MB * 1024 * 1024
    files = [(f.stat().st_mtime, f.stat().st_size, f) for f in root.glob("*/*.png")]
    total = sum(size for _, size, _ in files)
    if total <= limit:
        return
    for _, size, f in sorted(files):
        try:
            f.unlink()
        except OSError:
            continue
        total -= size
        if total <= limit:
            break

_WEB_MERCATOR_HALF_WORLD = 20037508.342789244


def _get_token_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _CDSE_TOKEN_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _CDSE_TOKEN_LOCKS[loop] = lock
    return lock


def _get_png_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _CDSE_PNG_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_CDSE_MAX_CONCURRENT_PNG)
        _CDSE_PNG_SEMAPHORES[loop] = sem
    return sem


def _get_in_flight_map() -> dict[str, asyncio.Future]:
    loop = asyncio.get_running_loop()
    mapping = _CDSE_IN_FLIGHT.get(loop)
    if mapping is None:
        mapping = {}
        _CDSE_IN_FLIGHT[loop] = mapping
    return mapping


def _bbox_4326_to_3857(bbox: tuple[float, float, float, float]) -> list[float]:
    """Convert an EPSG:4326 (min_lon, min_lat, max_lon, max_lat) bbox to EPSG:3857 meters."""
    r = _WEB_MERCATOR_HALF_WORLD
    min_lon, min_lat, max_lon, max_lat = bbox

    def _x(lon: float) -> float:
        return lon * r / 180.0

    def _y(lat: float) -> float:
        return math.log(math.tan((90.0 + lat) * math.pi / 360.0)) * r / math.pi

    return [_x(min_lon), _y(min_lat), _x(max_lon), _y(max_lat)]


def tile_xyz_to_bbox_3857(z: int, x: int, y: int) -> list[float]:
    """Convert a Web Mercator slippy-map tile (z, x, y) to its exact EPSG:3857 bbox."""
    n = 1 << z
    span = (2.0 * _WEB_MERCATOR_HALF_WORLD) / float(n)
    min_x = -_WEB_MERCATOR_HALF_WORLD + x * span
    max_x = -_WEB_MERCATOR_HALF_WORLD + (x + 1) * span
    max_y = _WEB_MERCATOR_HALF_WORLD - y * span
    min_y = _WEB_MERCATOR_HALF_WORLD - (y + 1) * span
    return [min_x, min_y, max_x, max_y]


def tile_intersects_bbox(
    z: int,
    x: int,
    y: int,
    bbox: tuple[float, float, float, float] = HORMUZ_BBOX,
) -> bool:
    """Return True when slippy-map tile (z, x, y) intersects the given EPSG:4326 bbox."""
    t_min_x, t_min_y, t_max_x, t_max_y = tile_xyz_to_bbox_3857(z, x, y)
    b_min_x, b_min_y, b_max_x, b_max_y = _bbox_4326_to_3857(bbox)
    return not (t_max_x <= b_min_x or t_min_x >= b_max_x or t_max_y <= b_min_y or t_min_y >= b_max_y)


def filter_persistent_static_targets(
    matched_pairs: list[tuple[dict, Optional[dict], Optional[float]]],
    prior_dark_points: list[tuple[str, float, float]],
    radius_km: float = PERSISTENT_CLUTTER_RADIUS_KM,
    min_prior_scenes: int = PERSISTENT_CLUTTER_MIN_PRIOR_SCENES,
) -> tuple[list[tuple[dict, Optional[dict], Optional[float]]], int]:
    """Drop unmatched (dark) detections that recur at the exact same spot across prior passes.

    Moving vessels will not sit dark within 250 m across >= 3 separate satellite overpasses,
    whereas unmasked rocks, buoys, and offshore platforms do. AIS-matched vessels are never dropped.
    """
    if not prior_dark_points:
        return matched_pairs, 0

    kept: list[tuple[dict, Optional[dict], Optional[float]]] = []
    suppressed = 0
    for target, ais_match, dist_km in matched_pairs:
        if ais_match is not None:
            kept.append((target, ais_match, dist_km))
            continue
        t_lat = target["latitude"]
        t_lon = target["longitude"]
        prior_scenes: set[str] = set()
        for p_scene, p_lat, p_lon in prior_dark_points:
            if abs(t_lat - p_lat) > 0.005 or abs(t_lon - p_lon) > 0.006:
                continue
            if haversine_km(t_lat, t_lon, p_lat, p_lon) <= radius_km:
                prior_scenes.add(p_scene)
                if len(prior_scenes) >= min_prior_scenes:
                    break
        if len(prior_scenes) >= min_prior_scenes:
            suppressed += 1
        else:
            kept.append((target, ais_match, dist_km))

    return kept, suppressed


def match_targets_to_ais(
    targets: list[dict],
    ais_candidates: list[dict],
    max_radius_km: float = AIS_MATCH_RADIUS_KM,
) -> list[tuple[dict, Optional[dict], Optional[float]]]:
    """Perform 1-to-1 greedy nearest-pair assignment between SAR detections and AIS vessels."""
    pairs: list[tuple[float, float, int, int]] = []
    for t_idx, target in enumerate(targets):
        for c_idx, cand in enumerate(ais_candidates):
            dist_km = haversine_km(target["latitude"], target["longitude"], cand["lat"], cand["lon"])
            if dist_km <= max_radius_km:
                pairs.append((dist_km, float(cand.get("dt", 0.0)), t_idx, c_idx))

    pairs.sort(key=lambda item: (item[0], item[1]))

    used_targets: set[int] = set()
    used_mmsis: set[int] = set()
    assigned: dict[int, tuple[dict, float]] = {}

    for dist_km, _dt, t_idx, c_idx in pairs:
        cand = ais_candidates[c_idx]
        mmsi = cand["mmsi"]
        if t_idx in used_targets or mmsi in used_mmsis:
            continue
        used_targets.add(t_idx)
        used_mmsis.add(mmsi)
        assigned[t_idx] = (cand, round(dist_km, 2))

    results: list[tuple[dict, Optional[dict], Optional[float]]] = []
    for t_idx, target in enumerate(targets):
        if t_idx in assigned:
            cand, dist_km = assigned[t_idx]
            results.append((target, cand, dist_km))
        else:
            results.append((target, None, None))
    return results


def _integral_2d(m: np.ndarray) -> np.ndarray:
    """Compute 2D summed-area table with 1-pixel zero padding on top/left."""
    h, w = m.shape
    padded = np.zeros((h + 1, w + 1), dtype=np.float64)
    padded[1:, 1:] = m
    return padded.cumsum(axis=0).cumsum(axis=1)


def _box_sum_from_integral(integral: np.ndarray, h: int, w: int, radius: int) -> np.ndarray:
    """Extract (2*radius+1)^2 axis-aligned window sums in O(N) from an integral image."""
    y0 = np.clip(np.arange(h) - radius, 0, h)
    y1 = np.clip(np.arange(h) + radius + 1, 0, h)
    x0 = np.clip(np.arange(w) - radius, 0, w)
    x1 = np.clip(np.arange(w) + radius + 1, 0, w)
    return (
        integral[y1[:, None], x1[None, :]]
        - integral[y0[:, None], x1[None, :]]
        - integral[y1[:, None], x0[None, :]]
        + integral[y0[:, None], x0[None, :]]
    )


def _box_mean_and_std(arr: np.ndarray, valid: np.ndarray, radius: int = 12) -> tuple[np.ndarray, np.ndarray]:
    """Fast O(N) 2D sliding-window mean & std using integral images (pure NumPy)."""
    h, w = arr.shape
    clean = np.where(valid, arr, 0.0).astype(np.float64)
    clean_sq = clean * clean
    cnt = valid.astype(np.float64)

    win_sum = _box_sum_from_integral(_integral_2d(clean), h, w, radius)
    win_sq = _box_sum_from_integral(_integral_2d(clean_sq), h, w, radius)
    win_cnt = _box_sum_from_integral(_integral_2d(cnt), h, w, radius)

    safe_cnt = np.maximum(win_cnt, 1.0)
    mean = win_sum / safe_cnt
    var = np.maximum((win_sq / safe_cnt) - mean * mean, 0.0)
    return mean, np.sqrt(var)


def _annular_mean_and_std(
    arr: np.ndarray,
    valid: np.ndarray,
    outer_radius: int = 16,
    guard_radius: int = 4,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fast O(N) hollow annular ring CFAR mean, std, and valid sample count."""
    h, w = arr.shape
    clean = np.where(valid, arr, 0.0).astype(np.float64)
    clean_sq = clean * clean
    cnt = valid.astype(np.float64)

    i_sum = _integral_2d(clean)
    i_sq = _integral_2d(clean_sq)
    i_cnt = _integral_2d(cnt)

    ring_sum = _box_sum_from_integral(i_sum, h, w, outer_radius) - _box_sum_from_integral(i_sum, h, w, guard_radius)
    ring_sq = _box_sum_from_integral(i_sq, h, w, outer_radius) - _box_sum_from_integral(i_sq, h, w, guard_radius)
    ring_cnt = _box_sum_from_integral(i_cnt, h, w, outer_radius) - _box_sum_from_integral(i_cnt, h, w, guard_radius)

    safe_cnt = np.maximum(ring_cnt, 1.0)
    mean = ring_sum / safe_cnt
    var = np.maximum((ring_sq / safe_cnt) - mean * mean, 0.0)
    return mean, np.sqrt(var), ring_cnt


def _dilate_mask(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    """Fast O(N) square binary dilation via integral image."""
    if radius <= 0 or not np.any(mask):
        return mask.astype(bool, copy=True)
    h, w = mask.shape
    integral = _integral_2d(mask.astype(np.float64))
    return _box_sum_from_integral(integral, h, w, radius) > 0.5


def _detect_radar_land(
    vv_db: np.ndarray,
    vh_db: np.ndarray,
    valid: np.ndarray,
    min_land_pixels: int = 60,
) -> np.ndarray:
    """Detect connected coastal/island landmass clutter before CFAR background estimation."""
    bright = valid & ((vh_db > -17.0) | (vv_db > -9.0))
    h, w = bright.shape
    visited = np.zeros((h, w), dtype=bool)
    land = np.zeros((h, w), dtype=bool)

    ys, xs = np.nonzero(bright)
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x]:
            continue
        queue = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        pixels: list[tuple[int, int]] = []
        while queue:
            cy, cx = queue.popleft()
            pixels.append((cy, cx))
            for dy in (-1, 0, 1):
                ny = cy + dy
                if ny < 0 or ny >= h:
                    continue
                for dx in (-1, 0, 1):
                    nx = cx + dx
                    if 0 <= nx < w and not visited[ny, nx] and bright[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
        if len(pixels) >= min_land_pixels:
            for py, px in pixels:
                land[py, px] = True

    return land


def detect_sar_targets(
    vv: np.ndarray,
    vh: np.ndarray,
    data_mask: np.ndarray,
    bbox: tuple[float, float, float, float],
    water_mask=HORMUZ_WATER_MASK,
    cfar_sigma: float = 4.5,
    min_vh_db: float = -18.5,
    min_vv_db: float = -10.0,
    static_vv: Optional[np.ndarray] = None,
    static_vh: Optional[np.ndarray] = None,
) -> list[dict]:
    """Detect ship targets in calibrated Sentinel-1 linear VV/VH backscatter arrays.

    Args:
        vv: 2D float array of linear VV backscatter (row 0 = max_lat / north).
        vh: 2D float array of linear VH backscatter.
        data_mask: 2D float/bool array (>0.5 means valid satellite observation).
        bbox: (min_lon, min_lat, max_lon, max_lat) geographic bounds of the tile.
        water_mask: Optional Shapely geometry restricting detections to open water.
        cfar_sigma: Minimum background-normalized z-score threshold.
        min_vh_db: Primary VH backscatter floor in dB.
        min_vv_db: Primary VV backscatter floor in dB (when VH unavailable or corroborating).
        static_vv: Optional multi-temporal baseline VV array of fixed clutter/platforms.
        static_vh: Optional multi-temporal baseline VH array of fixed clutter/platforms.

    Returns:
        List of target dicts with latitude, longitude, radar_strength_db,
        estimated_length_m, and confidence.
    """
    h, w = vv.shape
    if h == 0 or w == 0:
        return []

    valid = (data_mask > 0.5) & np.isfinite(vv) & np.isfinite(vh) & ((vv > 0) | (vh > 0))
    if not np.any(valid):
        return []

    # Clamp deep thermal-noise dropouts so -60 dB pixels don't inflate local sea std
    vv_db = np.clip(10.0 * np.log10(np.maximum(vv, 1e-6)), -30.0, 15.0)
    vh_db = np.clip(10.0 * np.log10(np.maximum(vh, 1e-6)), -32.0, 15.0)

    # Mask large connected land masses + multi-temporal static platforms/rocks before CFAR
    radar_land = _detect_radar_land(vv_db, vh_db, valid, min_land_pixels=60)
    excluded = _dilate_mask(radar_land, radius=2) if np.any(radar_land) else np.zeros((h, w), dtype=bool)

    if static_vv is not None and static_vh is not None and static_vv.shape == vv.shape and static_vh.shape == vh.shape:
        if np.any(static_vh > 1e-6) or np.any(static_vv > 1e-6):
            static_vh_db = np.where(static_vh > 1e-6, 10.0 * np.log10(np.maximum(static_vh, 1e-6)), -99.0)
            static_vv_db = np.where(static_vv > 1e-6, 10.0 * np.log10(np.maximum(static_vv, 1e-6)), -99.0)
            static_clutter = (static_vh_db > -20.5) | (static_vv_db > -12.5)
            if np.any(static_clutter):
                excluded |= _dilate_mask(static_clutter, radius=3)

    sea_valid = valid & (~excluded)
    if not np.any(sea_valid):
        return []

    # Adaptive annular window radii so small unit-test patches and full tiles both work
    r_out = min(16, max(6, min(h, w) // 8))
    r_in = min(4, max(2, r_out // 4))
    min_bg_cnt = min(30, max(8, (r_out * r_out) // 4))

    has_vh = bool(np.any(sea_valid & (vh > 1e-5)))

    # 2-pass truncated annular CFAR on VV (strips outliers/neighbor ships from bg stats)
    mv0, sv0, _ = _annular_mean_and_std(vv_db, sea_valid, outer_radius=r_out, guard_radius=r_in)
    bgv_clean = sea_valid & (vv_db < (mv0 + 2.5 * np.maximum(sv0, 1.5)))
    mv1, sv1, vv_cnt = _annular_mean_and_std(vv_db, bgv_clean, outer_radius=r_out, guard_radius=r_in)
    z_vv = (vv_db - mv1) / np.maximum(sv1, 1.2)

    if has_vh:
        mh0, sh0, _ = _annular_mean_and_std(vh_db, sea_valid, outer_radius=r_out, guard_radius=r_in)
        bgh_clean = sea_valid & (vh_db < (mh0 + 2.5 * np.maximum(sh0, 1.5)))
        mh1, sh1, vh_cnt = _annular_mean_and_std(vh_db, bgh_clean, outer_radius=r_out, guard_radius=r_in)
        z_vh = (vh_db - mh1) / np.maximum(sh1, 1.2)

        primary_db = vh_db
        z_score = z_vh
        candidates = (
            sea_valid
            & (vh_cnt >= min_bg_cnt)
            & (
                ((vh_db > min_vh_db) & (z_vh > cfar_sigma))
                | (
                    (vh_db > (min_vh_db - 2.0))
                    & (z_vh > cfar_sigma)
                    & (vv_db > (min_vv_db - 3.0))
                    & (z_vv > 4.0)
                )
            )
        )
    else:
        primary_db = vv_db
        z_score = z_vv
        candidates = sea_valid & (vv_cnt >= min_bg_cnt) & (vv_db > min_vv_db) & (z_vv > cfar_sigma)

    ys, xs = np.nonzero(candidates)
    if len(ys) == 0:
        return []

    min_lon, min_lat, max_lon, max_lat = bbox
    lat_per_px = (max_lat - min_lat) / float(h)
    lon_per_px = (max_lon - min_lon) / float(w)
    mid_lat_rad = math.radians((min_lat + max_lat) / 2.0)
    meters_per_px_y = lat_per_px * 111_320.0
    meters_per_px_x = lon_per_px * 111_320.0 * math.cos(mid_lat_rad)
    px_size_m = (meters_per_px_x + meters_per_px_y) / 2.0

    # 8-connected component clustering
    visited = np.zeros((h, w), dtype=bool)
    detections: list[dict] = []

    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x]:
            continue
        queue = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        pixels: list[tuple[int, int]] = []

        while queue:
            cy, cx = queue.popleft()
            pixels.append((cy, cx))
            if len(pixels) > 80:
                # Drain cluster so we don't re-visit it, then reject as land/artifact
                continue
            for dy in (-1, 0, 1):
                ny = cy + dy
                if ny < 0 or ny >= h:
                    continue
                for dx in (-1, 0, 1):
                    nx = cx + dx
                    if nx < 0 or nx >= w or visited[ny, nx] or not candidates[ny, nx]:
                        continue
                    visited[ny, nx] = True
                    queue.append((ny, nx))

        # Reject huge land/island returns
        if len(pixels) > 60:
            continue

        # Intensity-weighted centroid
        peak_db = -99.0
        peak_z = 0.0
        peak_z_vv = 0.0
        w_sum = 0.0
        y_sum = 0.0
        x_sum = 0.0
        min_py, max_py = h, 0
        min_px, max_px = w, 0

        for py, px in pixels:
            val_db = float(primary_db[py, px])
            val_z = float(z_score[py, px])
            val_z_vv = float(z_vv[py, px])
            if val_db > peak_db:
                peak_db = val_db
            if val_z > peak_z:
                peak_z = val_z
            if val_z_vv > peak_z_vv:
                peak_z_vv = val_z_vv
            weight = max(val_z, 1.0)
            w_sum += weight
            y_sum += py * weight
            x_sum += px * weight
            if py < min_py:
                min_py = py
            if py > max_py:
                max_py = py
            if px < min_px:
                min_px = px
            if px > max_px:
                max_px = px

        # Reject weak 1-pixel speckle unless dual-pol corroborated or high SNR
        if len(pixels) == 1:
            strong_single = peak_z >= (cfar_sigma + 1.5)
            dual_pol_confirmed = has_vh and peak_z >= cfar_sigma and peak_z_vv >= 4.0
            if not (strong_single or dual_pol_confirmed):
                continue

        cy_f = y_sum / w_sum
        cx_f = x_sum / w_sum
        lat = max_lat - (cy_f + 0.5) * lat_per_px
        lon = min_lon + (cx_f + 0.5) * lon_per_px

        if water_mask is not None and not water_mask.contains(Point(lon, lat)):
            continue

        span_y_m = (max_py - min_py + 1) * meters_per_px_y
        span_x_m = (max_px - min_px + 1) * meters_per_px_x
        est_len = math.hypot(span_x_m, span_y_m)
        est_len = round(min(max(est_len, px_size_m * 0.6), 450.0), 1)

        conf = min(0.99, round(0.55 + min(peak_z - cfar_sigma, 8.0) * 0.055, 2))
        detections.append({
            "latitude": round(lat, 5),
            "longitude": round(lon, 5),
            "radar_strength_db": round(peak_db, 2),
            "estimated_length_m": est_len,
            "confidence": conf,
        })

    return detections


def _parse_cdse_timestamp(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


OVERPASS_DEDUP_WINDOW_MINUTES = 15


def _overpass_bucket(ts: datetime) -> str:
    """Bucket a timestamp into 30-minute UTC windows so adjacent 25s SAR slices share a key."""
    utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    half_hour = "00" if utc.minute < 30 else "30"
    return utc.strftime("%Y%m%d%H") + half_hour


def _make_dedup_key(source: str, acquired_at: datetime, lat: float, lon: float) -> str:
    raw = f"{source}:{_overpass_bucket(acquired_at)}:{lat:.3f}:{lon:.3f}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:40]


class Sentinel1SARDetector:
    """Periodic worker for cataloging and processing Copernicus Sentinel-1 SAR passes over Hormuz."""

    def __init__(self) -> None:
        self._logged_missing_creds = False

    async def run_periodic(self) -> None:
        """Catalog & process Sentinel-1 SAR passes on startup and periodically."""
        if not settings.SENTINEL1_ENABLED:
            logger.info("Sentinel-1 SAR detector disabled via SENTINEL1_ENABLED=false.")
            return

        await asyncio.sleep(40)
        interval = max(1, int(settings.SENTINEL1_RUN_INTERVAL_HOURS)) * 3600
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Sentinel1SARDetector error: {type(e).__name__}: {e}")
                await asyncio.sleep(15 * 60)
                continue
            await asyncio.sleep(interval)

    async def run_once(self) -> dict:
        """Discover recent Sentinel-1 Hormuz passes and run SAR ship detection if credentials exist."""
        scenes = await self._catalog_hormuz_scenes()
        has_creds = bool(settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET)
        if not has_creds:
            if not self._logged_missing_creds:
                logger.info(
                    "🛰️ Copernicus Sentinel-1 catalog synced (%d Hormuz scenes). "
                    "Set free CDSE_CLIENT_ID and CDSE_CLIENT_SECRET to enable automatic SAR ship extraction.",
                    len(scenes),
                )
                self._logged_missing_creds = True
            return {"cataloged": len(scenes), "processed": 0, "detections": 0}

        processed = 0
        merged_slices = 0
        total_detections = 0
        token = await self._get_cdse_token()
        if not token:
            return {"cataloged": len(scenes), "processed": 0, "detections": 0}

        async with async_session() as session:
            pending_rows = (
                await session.execute(
                    select(SatelliteScene)
                    .where(
                        SatelliteScene.chokepoint_name == "Strait of Hormuz",
                        SatelliteScene.status.in_(("cataloged", "skipped_no_creds")),
                    )
                    .order_by(SatelliteScene.acquired_at.desc())
                    .limit(12)
                )
            ).scalars().all()

            already_processed_times = list(
                (
                    await session.execute(
                        select(SatelliteScene.acquired_at).where(
                            SatelliteScene.chokepoint_name == "Strait of Hormuz",
                            SatelliteScene.status == "processed",
                        )
                    )
                ).scalars().all()
            )

        dedup_window = timedelta(minutes=OVERPASS_DEDUP_WINDOW_MINUTES)

        for scene in pending_rows:
            if processed >= 3:
                break

            # Sentinel-1 splits a single pass into adjacent ~25s slices; our Process API
            # query already mosaics ±15 min around acquired_at, so skip redundant slices.
            if any(abs(scene.acquired_at - pt) <= dedup_window for pt in already_processed_times):
                async with async_session() as session:
                    db_scene = await session.get(SatelliteScene, scene.scene_id)
                    if db_scene:
                        db_scene.status = "merged_into_pass"
                        db_scene.detections_count = 0
                        db_scene.dark_detections_count = 0
                        db_scene.processed_at = datetime.now(timezone.utc)
                        await session.commit()
                merged_slices += 1
                continue

            try:
                count = await self._process_scene(scene, token)
                processed += 1
                total_detections += count
                already_processed_times.append(scene.acquired_at)
            except Exception as e:
                logger.error(f"Failed processing Sentinel-1 scene {scene.scene_id}: {e}")
                async with async_session() as session:
                    db_scene = await session.get(SatelliteScene, scene.scene_id)
                    if db_scene:
                        db_scene.status = "error"
                        db_scene.error_message = str(e)[:500]
                        await session.commit()

        logger.info(
            f"🛰️ Sentinel-1 SAR cycle complete: cataloged={len(scenes)}, "
            f"processed={processed}, merged_slices={merged_slices}, detections={total_detections}"
        )
        return {
            "cataloged": len(scenes),
            "processed": processed,
            "merged_slices": merged_slices,
            "detections": total_detections,
        }

    async def _catalog_hormuz_scenes(self) -> list[dict]:
        """Query the public Copernicus OData Catalog for recent Sentinel-1 GRD passes over Hormuz."""
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=int(settings.SENTINEL1_LOOKBACK_DAYS))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        odata_filter = (
            "Collection/Name eq 'SENTINEL-1' "
            "and Attributes/OData.CSC.StringAttribute/any("
            "att:att/Name eq 'productType' and att/OData.CSC.StringAttribute/Value eq 'GRD') "
            f"and ContentDate/Start gt {cutoff} "
            f"and OData.CSC.Intersects(area=geography'SRID=4326;{HORMUZ_WKT}')"
        )
        params = {
            "$filter": odata_filter,
            "$orderby": "ContentDate/Start desc",
            "$top": "15",
        }

        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.get(CDSE_CATALOG_URL, params=params)
            resp.raise_for_status()
            items = resp.json().get("value") or []

        if not items:
            return []

        has_creds = bool(settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET)
        default_status = "cataloged" if has_creds else "skipped_no_creds"

        records = []
        for item in items:
            name = item.get("Name")
            start = _parse_cdse_timestamp((item.get("ContentDate") or {}).get("Start"))
            if not name or not start:
                continue
            sat = name.split("_")[0][:16] if "_" in name else "S1"
            geo = item.get("GeoFootprint")
            records.append({
                "scene_id": name[:128],
                "satellite": sat,
                "chokepoint_name": "Strait of Hormuz",
                "acquired_at": start,
                "footprint_geojson": json.dumps(geo) if geo else None,
                "status": default_status,
            })

        if records:
            async with async_session() as session:
                stmt = pg_insert(SatelliteScene).values(records).on_conflict_do_nothing(
                    index_elements=["scene_id"]
                )
                await session.execute(stmt)
                await session.commit()

        return records

    async def _get_cdse_token(self, force_refresh: bool = False) -> Optional[str]:
        """Obtain (and cache) an OAuth2 access token from Copernicus Data Space Ecosystem."""
        if not settings.CDSE_CLIENT_ID or not settings.CDSE_CLIENT_SECRET:
            return None

        now = time.monotonic()
        if not force_refresh and _CDSE_TOKEN_CACHE.get("client_id") == settings.CDSE_CLIENT_ID:
            if _CDSE_TOKEN_CACHE.get("token") and float(_CDSE_TOKEN_CACHE.get("expires_at") or 0.0) > now:
                return str(_CDSE_TOKEN_CACHE["token"])
            if float(_CDSE_TOKEN_CACHE.get("backoff_until") or 0.0) > now:
                return None

        async with _get_token_lock():
            now = time.monotonic()
            if not force_refresh and _CDSE_TOKEN_CACHE.get("client_id") == settings.CDSE_CLIENT_ID:
                if _CDSE_TOKEN_CACHE.get("token") and float(_CDSE_TOKEN_CACHE.get("expires_at") or 0.0) > now:
                    return str(_CDSE_TOKEN_CACHE["token"])
                if float(_CDSE_TOKEN_CACHE.get("backoff_until") or 0.0) > now:
                    return None

            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(
                        CDSE_TOKEN_URL,
                        data={
                            "grant_type": "client_credentials",
                            "client_id": settings.CDSE_CLIENT_ID,
                            "client_secret": settings.CDSE_CLIENT_SECRET,
                        },
                    )
            except httpx.HTTPError as exc:
                _CDSE_TOKEN_CACHE["client_id"] = settings.CDSE_CLIENT_ID
                _CDSE_TOKEN_CACHE["backoff_until"] = time.monotonic() + _CDSE_TOKEN_ERROR_BACKOFF_S
                logger.warning(f"CDSE OAuth token request failed ({type(exc).__name__}): {exc}")
                return None

            if resp.status_code != 200:
                snippet = " ".join(resp.text[:200].split())
                if resp.status_code >= 500 or resp.status_code == 429:
                    _CDSE_TOKEN_CACHE["client_id"] = settings.CDSE_CLIENT_ID
                    _CDSE_TOKEN_CACHE["backoff_until"] = time.monotonic() + _CDSE_TOKEN_ERROR_BACKOFF_S
                logger.warning(
                    f"CDSE OAuth token request failed (HTTP {resp.status_code}): {snippet}"
                )
                return None

            body = resp.json()
            token = body.get("access_token")
            if not token:
                return None
            try:
                expires_in = float(body.get("expires_in", 600))
            except (TypeError, ValueError):
                expires_in = 600.0
            _CDSE_TOKEN_CACHE["client_id"] = settings.CDSE_CLIENT_ID
            _CDSE_TOKEN_CACHE["token"] = token
            _CDSE_TOKEN_CACHE["expires_at"] = time.monotonic() + max(expires_in - 60.0, 30.0)
            _CDSE_TOKEN_CACHE["backoff_until"] = 0.0
            return str(token)

    async def _post_process_tiff(
        self,
        client: httpx.AsyncClient,
        token: str,
        payload: dict,
        max_retries: int = 4,
    ) -> tuple[bool, Optional[np.ndarray]]:
        """Post a Sentinel Hub Process API request, retrying HTTP 429 with Retry-After backoff."""
        for attempt in range(max_retries):
            resp = await client.post(
                CDSE_PROCESS_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "image/tiff",
                },
                json=payload,
            )
            if resp.status_code == 429:
                raw_retry = resp.headers.get("Retry-After", "8000")
                try:
                    retry_val = float(raw_retry)
                except (TypeError, ValueError):
                    retry_val = 8000.0
                # CDSE returns Retry-After in milliseconds (e.g. 5000); handle seconds if <= 120
                wait_s = (retry_val / 1000.0) if retry_val > 120.0 else retry_val
                wait_s = min(max(wait_s, 4.0), 60.0) + 1.5
                logger.info(
                    f"CDSE 429 rate-limited (attempt {attempt + 1}/{max_retries}); retrying in {wait_s:.1f}s"
                )
                await asyncio.sleep(wait_s)
                continue
            if resp.status_code == 403:
                # Try once with Retry-After header, then fall back to quota backoff
                raw_retry = resp.headers.get("Retry-After")
                if raw_retry is not None:
                    try:
                        retry_val = float(raw_retry)
                    except (TypeError, ValueError):
                        retry_val = 60.0
                    wait_s = (retry_val / 1000.0) if retry_val > 120.0 else retry_val
                    wait_s = min(max(wait_s, 4.0), 60.0) + 1.5
                    logger.info(
                        f"CDSE 403 with Retry-After {wait_s:.1f}s; retrying once"
                    )
                    await asyncio.sleep(wait_s)
                    resp = await client.post(
                        CDSE_PROCESS_URL,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Accept": "image/tiff",
                        },
                        json=payload,
                    )
                    if resp.status_code == 403:
                        _note_process_forbidden(resp)
                    elif resp.status_code in (429, 502, 503, 504):
                        _note_process_forbidden(resp)
                    else:
                        resp.raise_for_status()
                    arr = tifffile.imread(io.BytesIO(resp.content))
                    return False, arr
                else:
                    _note_process_forbidden(resp)
            resp.raise_for_status()
            arr = tifffile.imread(io.BytesIO(resp.content))
            return False, arr

        logger.warning(f"CDSE 429 persisted after {max_retries} attempts; skipping tile.")
        return True, None

    async def _fetch_sar_tile(
        self,
        client: httpx.AsyncClient,
        token: str,
        bbox: tuple[float, float, float, float],
        acquired_at: datetime,
        width: int = 1600,
        height: int = 1000,
    ) -> Optional[np.ndarray]:
        """Fetch a float32 GeoTIFF (5-band multi-temporal baseline, falling back to 3-band single-scene)."""
        acq_utc = (
            acquired_at.astimezone(timezone.utc)
            if acquired_at.tzinfo
            else acquired_at.replace(tzinfo=timezone.utc)
        )
        t_from_mt = (acq_utc - timedelta(days=MULTITEMPORAL_LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_to_mt = (acq_utc + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        orbit_dir = _orbit_direction_for_hormuz(acq_utc)

        mt_payload = {
            "input": {
                "bounds": {
                    "bbox": list(bbox),
                    "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
                },
                "data": [
                    {
                        "type": "sentinel-1-grd",
                        "dataFilter": {
                            "timeRange": {"from": t_from_mt, "to": t_to_mt},
                            "mosaickingOrder": "mostRecent",
                            "acquisitionMode": "IW",
                            "polarization": "DV",
                            "orbitDirection": orbit_dir,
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
                "responses": [
                    {"identifier": "default", "format": {"type": "image/tiff"}}
                ],
            },
            "evalscript": _build_multitemporal_evalscript(acq_utc.strftime("%Y-%m-%d")),
        }

        try:
            rate_limited, arr = await self._post_process_tiff(client, token, mt_payload)
            if rate_limited:
                return None
            if arr is not None and arr.ndim == 3 and arr.shape[2] >= 5:
                return arr
            logger.warning("Multi-temporal Sentinel-1 response missing 5 bands; falling back to single-scene.")
        except Exception as exc:
            logger.warning(f"Multi-temporal Sentinel-1 fetch failed ({exc}); falling back to 3-band single-scene.")

        t_from = (acq_utc - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_to = (acq_utc + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        fallback_payload = {
            "input": {
                "bounds": {
                    "bbox": list(bbox),
                    "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
                },
                "data": [
                    {
                        "type": "sentinel-1-grd",
                        "dataFilter": {
                            "timeRange": {"from": t_from, "to": t_to},
                            "acquisitionMode": "IW",
                            "polarization": "DV",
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
                "responses": [
                    {"identifier": "default", "format": {"type": "image/tiff"}}
                ],
            },
            "evalscript": SENTINEL1_EVALSCRIPT,
        }

        rate_limited, arr = await self._post_process_tiff(client, token, fallback_payload)
        if rate_limited:
            return None
        return arr

    async def _process_scene(self, scene: SatelliteScene, token: str) -> int:
        """Tile the Hormuz AOI (2x2 with interior seam overlap), run CFAR target detection, and fuse with AIS."""
        min_lon, min_lat, max_lon, max_lat = HORMUZ_BBOX
        mid_lon = (min_lon + max_lon) / 2.0
        mid_lat = (min_lat + max_lat) / 2.0
        pad = 0.02
        sub_boxes = [
            (min_lon, min_lat, min(max_lon, mid_lon + pad), min(max_lat, mid_lat + pad)),
            (max(min_lon, mid_lon - pad), min_lat, max_lon, min(max_lat, mid_lat + pad)),
            (min_lon, max(min_lat, mid_lat - pad), min(max_lon, mid_lon + pad), max_lat),
            (max(min_lon, mid_lon - pad), max(min_lat, mid_lat - pad), max_lon, max_lat),
        ]

        raw_targets: list[dict] = []
        async with httpx.AsyncClient(timeout=60.0) as client:
            for tile_idx, tile_box in enumerate(sub_boxes):
                if tile_idx > 0:
                    await asyncio.sleep(2.5)
                arr = await self._fetch_sar_tile(client, token, tile_box, scene.acquired_at)
                if arr is None or arr.ndim != 3 or arr.shape[2] < 3:
                    logger.warning(f"Skipping empty/rate-limited SAR tile {tile_idx} for {scene.scene_id}")
                    continue
                vv = arr[:, :, 0]
                vh = arr[:, :, 1]
                mask = arr[:, :, 2]
                static_vv = arr[:, :, 3] if arr.shape[2] >= 5 else None
                static_vh = arr[:, :, 4] if arr.shape[2] >= 5 else None
                raw_targets.extend(
                    detect_sar_targets(vv, vh, mask, tile_box, static_vv=static_vv, static_vh=static_vh)
                )

        # Deduplicate targets near tile seams (within 0.4 km)
        deduped_targets: list[dict] = []
        for t in raw_targets:
            if any(
                haversine_km(t["latitude"], t["longitude"], e["latitude"], e["longitude"]) < 0.4
                for e in deduped_targets
            ):
                continue
            deduped_targets.append(t)

        # Cross-match against our AIS vessel positions within ±60 min (1-to-1 greedy nearest pair)
        ais_candidates = await self._load_ais_candidates(scene.acquired_at)
        matched_pairs = match_targets_to_ais(deduped_targets, ais_candidates)

        # Suppress recurring stationary rocks/platforms/buoys that fired dark in >=2 prior passes
        prior_dark_points = await self._load_prior_dark_points(scene.scene_id, scene.acquired_at)
        matched_pairs, suppressed_static = filter_persistent_static_targets(matched_pairs, prior_dark_points)

        rows_to_insert = []
        dark_count = 0
        for t, best_match, best_dist in matched_pairs:
            is_dark = best_match is None
            if is_dark:
                dark_count += 1

            rows_to_insert.append({
                "source": "copernicus_s1",
                "scene_id": scene.scene_id,
                "detected_at": scene.acquired_at,
                "latitude": t["latitude"],
                "longitude": t["longitude"],
                "chokepoint_name": scene.chokepoint_name,
                "estimated_length_m": t["estimated_length_m"],
                "radar_strength_db": t["radar_strength_db"],
                "confidence": t["confidence"],
                "is_dark": is_dark,
                "matched_mmsi": best_match["mmsi"] if best_match else None,
                "matched_vessel_name": best_match["name"] if best_match else None,
                "match_distance_km": best_dist,
                "detection_count": 1,
                "dedup_key": _make_dedup_key(
                    "copernicus_s1", scene.acquired_at, t["latitude"], t["longitude"]
                ),
            })

        async with async_session() as session:
            # Remove prior detections for this scene so reprocessing atomically refreshes it
            await session.execute(
                delete(SatelliteDetection).where(
                    SatelliteDetection.scene_id == scene.scene_id,
                    SatelliteDetection.source == "copernicus_s1",
                )
            )
            if rows_to_insert:
                stmt = pg_insert(SatelliteDetection).values(rows_to_insert).on_conflict_do_nothing(
                    index_elements=["dedup_key"]
                )
                await session.execute(stmt)

            db_scene = await session.get(SatelliteScene, scene.scene_id)
            if db_scene:
                db_scene.status = "processed"
                db_scene.detections_count = len(rows_to_insert)
                db_scene.dark_detections_count = dark_count
                db_scene.processed_at = datetime.now(timezone.utc)
                db_scene.error_message = None

            await session.commit()

        logger.info(
            f"🛰️ Processed Sentinel-1 scene {scene.scene_id}: "
            f"{len(rows_to_insert)} targets ({dark_count} dark, "
            f"{len(rows_to_insert) - dark_count} AIS-matched, "
            f"{suppressed_static} persistent-static suppressed)"
        )
        return len(rows_to_insert)

    async def reprocess_scenes(
        self,
        scene_id: Optional[str] = None,
        days: int = 14,
        limit: int = 6,
    ) -> dict:
        """Re-run Sentinel-1 CFAR detection on an explicit scene or recent Hormuz overpasses."""
        token = await self._get_cdse_token()
        if not token:
            return {
                "reprocessed": 0,
                "total_detections": 0,
                "scenes": [],
                "error": "cdse_token_unavailable",
            }

        target_scenes: list[SatelliteScene] = []
        async with async_session() as session:
            if scene_id:
                row = await session.get(SatelliteScene, scene_id)
                if row is None:
                    return {
                        "reprocessed": 0,
                        "total_detections": 0,
                        "scenes": [],
                        "error": "scene_not_found",
                    }
                target_scenes = [
                    SatelliteScene(
                        scene_id=row.scene_id,
                        satellite=row.satellite,
                        chokepoint_name=row.chokepoint_name,
                        acquired_at=row.acquired_at,
                    )
                ]
            else:
                cutoff = datetime.now(timezone.utc) - timedelta(days=days)
                rows = (
                    await session.execute(
                        select(SatelliteScene)
                        .where(
                            SatelliteScene.chokepoint_name == "Strait of Hormuz",
                            SatelliteScene.acquired_at >= cutoff,
                            SatelliteScene.status != "merged_into_pass",
                        )
                        .order_by(SatelliteScene.acquired_at.desc())
                        .limit(limit)
                    )
                ).scalars().all()
                target_scenes = [
                    SatelliteScene(
                        scene_id=r.scene_id,
                        satellite=r.satellite,
                        chokepoint_name=r.chokepoint_name,
                        acquired_at=r.acquired_at,
                    )
                    for r in rows
                ]

        results = []
        total_detections = 0
        for sc in target_scenes:
            count = await self._process_scene(sc, token)
            total_detections += count
            results.append({"scene_id": sc.scene_id, "detections": count})

        return {
            "reprocessed": len(results),
            "total_detections": total_detections,
            "scenes": results,
        }

    async def _load_ais_candidates(self, acquired_at: datetime) -> list[dict]:
        """Load AIS vessel positions in Hormuz around the satellite overpass timestamp."""
        min_lon, min_lat, max_lon, max_lat = HORMUZ_BBOX
        t_start = acquired_at - timedelta(minutes=AIS_MATCH_WINDOW_MINUTES)
        t_end = acquired_at + timedelta(minutes=AIS_MATCH_WINDOW_MINUTES)

        candidates: dict[int, dict] = {}
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        VesselPosition.mmsi,
                        VesselPosition.latitude,
                        VesselPosition.longitude,
                        VesselPosition.time,
                        Vessel.name,
                    )
                    .join(Vessel, Vessel.mmsi == VesselPosition.mmsi, isouter=True)
                    .where(
                        and_(
                            VesselPosition.time.between(t_start, t_end),
                            VesselPosition.latitude.between(min_lat - 0.1, max_lat + 0.1),
                            VesselPosition.longitude.between(min_lon - 0.1, max_lon + 0.1),
                        )
                    )
                )
            ).all()

            for mmsi, lat, lon, ts, name in rows:
                dt = abs((ts - acquired_at).total_seconds())
                existing = candidates.get(mmsi)
                if existing is None or dt < existing["dt"]:
                    candidates[mmsi] = {"mmsi": mmsi, "lat": lat, "lon": lon, "name": name, "dt": dt}

        return list(candidates.values())

    async def _load_prior_dark_points(
        self,
        current_scene_id: str,
        acquired_at: datetime,
    ) -> list[tuple[str, float, float]]:
        """Load dark SAR detections from other scenes over the last 60 days for static-clutter filtering."""
        acq_utc = (
            acquired_at.astimezone(timezone.utc)
            if acquired_at.tzinfo
            else acquired_at.replace(tzinfo=timezone.utc)
        )
        t_start = acq_utc - timedelta(days=PERSISTENT_CLUTTER_LOOKBACK_DAYS)
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        SatelliteDetection.scene_id,
                        SatelliteDetection.latitude,
                        SatelliteDetection.longitude,
                    ).where(
                        and_(
                            SatelliteDetection.source == "copernicus_s1",
                            SatelliteDetection.is_dark.is_(True),
                            SatelliteDetection.scene_id.isnot(None),
                            SatelliteDetection.scene_id != current_scene_id,
                            SatelliteDetection.detected_at >= t_start,
                        )
                    )
                )
            ).all()
        return [(str(sid), float(lat), float(lon)) for sid, lat, lon in rows]


async def _fetch_sar_png(
    *,
    cache: OrderedDict[str, bytes],
    cache_key: str,
    cache_max: int,
    acquired_at: datetime,
    bbox: Optional[tuple[float, float, float, float]] = None,
    bbox_3857: Optional[list[float]] = None,
    width: int,
    height: int,
    speckle_window: int = 0,
    data_type: str = "sentinel-1-grd",
    evalscript: Optional[str] = None,
) -> Optional[bytes]:
    """Fetch a Sentinel-1 (or Sentinel-2) RGBA PNG in EPSG:3857 with LRU caching & deduplication.

    ``data_type`` selects the Sentinel Hub collection: ``sentinel-1-grd`` (radar, default)
    or ``sentinel-2-l2a`` (optical true colour, used by STS satellite verification).
    """
    global _CDSE_PROCESS_BACKOFF_UNTIL
    cached = cache.get(cache_key)
    if cached is not None:
        cache.move_to_end(cache_key)
        return cached

    disk_path = _disk_cache_file(
        cache_key,
        data_type,
        width,
        height,
        speckle_window,
        evalscript or SENTINEL1_OVERLAY_EVALSCRIPT,
    )
    on_disk = await asyncio.to_thread(_disk_cache_read, disk_path)
    if on_disk:
        cache[cache_key] = on_disk
        cache.move_to_end(cache_key)
        while len(cache) > cache_max:
            cache.popitem(last=False)
        return on_disk

    if _CDSE_PROCESS_BACKOFF_UNTIL > time.monotonic():
        return None

    if bbox_3857 is None:
        if bbox is None:
            raise ValueError("Either bbox or bbox_3857 must be provided")
        bbox_3857 = _bbox_4326_to_3857(bbox)

    in_flight = _get_in_flight_map()
    flight_key = f"{id(cache)}:{cache_key}"
    existing = in_flight.get(flight_key)
    if existing is not None:
        return await asyncio.shield(existing)

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Optional[bytes]] = loop.create_future()
    in_flight[flight_key] = fut

    try:
        token = await Sentinel1SARDetector()._get_cdse_token()
        if not token:
            fut.set_result(None)
            return None

        acq_utc = (
            acquired_at.astimezone(timezone.utc)
            if acquired_at.tzinfo
            else acquired_at.replace(tzinfo=timezone.utc)
        )
        t_from = (acq_utc - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_to = (acq_utc + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")

        if data_type == "sentinel-1-grd":
            processing: dict = {
                "backCoeff": "SIGMA0_ELLIPSOID",
                "orthorectify": True,
                "demInstance": "COPERNICUS_30",
                "upsampling": "BILINEAR",
                "downsampling": "BILINEAR",
            }
            if speckle_window >= 3:
                processing["speckleFilter"] = {
                    "type": "LEE",
                    "windowSizeX": speckle_window,
                    "windowSizeY": speckle_window,
                }
            data_entry: dict = {
                "type": "sentinel-1-grd",
                "dataFilter": {
                    "timeRange": {"from": t_from, "to": t_to},
                    "acquisitionMode": "IW",
                    "polarization": "DV",
                },
                "processing": processing,
            }
        else:
            data_entry = {
                "type": data_type,
                "dataFilter": {
                    "timeRange": {"from": t_from, "to": t_to},
                    "maxCloudCoverage": 100,
                },
                "processing": {"upsampling": "BICUBIC", "downsampling": "BILINEAR"},
            }

        payload = {
            "input": {
                "bounds": {
                    "bbox": bbox_3857,
                    "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/3857"},
                },
                "data": [data_entry],
            },
            "output": {
                "width": width,
                "height": height,
                "responses": [
                    {"identifier": "default", "format": {"type": "image/png"}}
                ],
            },
            "evalscript": evalscript or SENTINEL1_OVERLAY_EVALSCRIPT,
        }

        png_bytes: Optional[bytes] = None
        refreshed_token = False
        async with _get_png_semaphore():
            async with httpx.AsyncClient(timeout=45.0) as client:
                for attempt in range(3):
                    resp = await client.post(
                        CDSE_PROCESS_URL,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Accept": "image/png",
                        },
                        json=payload,
                    )
                    if resp.status_code == 401 and not refreshed_token:
                        refreshed_token = True
                        fresh = await Sentinel1SARDetector()._get_cdse_token(force_refresh=True)
                        if fresh:
                            token = fresh
                            continue
                    if resp.status_code == 403:
                        # Try once with Retry-After header, then fall back to quota backoff
                        raw_retry = resp.headers.get("Retry-After")
                        if raw_retry is not None:
                            try:
                                retry_val = float(raw_retry)
                            except (TypeError, ValueError):
                                retry_val = 60.0
                            wait_s = (retry_val / 1000.0) if retry_val > 120.0 else retry_val
                            wait_s = min(max(wait_s, 4.0), 60.0) + 1.5
                            logger.info(
                                f"CDSE 403 with Retry-After {wait_s:.1f}s; retrying once"
                            )
                            await asyncio.sleep(wait_s)
                            resp = await client.post(
                                CDSE_PROCESS_URL,
                                headers={
                                    "Authorization": f"Bearer {token}",
                                    "Content-Type": "application/json",
                                    "Accept": "image/png",
                                },
                                json=payload,
                            )
                            if resp.status_code == 403:
                                _note_process_forbidden(resp)
                                fut.set_result(None)
                                return None
                            elif resp.status_code in (429, 502, 503, 504):
                                _note_process_forbidden(resp)
                                fut.set_result(None)
                                return None
                            else:
                                resp.raise_for_status()
                            png_bytes = resp.content
                        else:
                            _note_process_forbidden(resp)
                            fut.set_result(None)
                            return None
                    if resp.status_code in (429, 502, 503, 504):
                        if attempt < 2:
                            raw_retry = resp.headers.get("Retry-After", "1500")
                            try:
                                retry_val = float(raw_retry)
                            except (TypeError, ValueError):
                                retry_val = 1500.0
                            wait_s = (retry_val / 1000.0) if retry_val > 120.0 else retry_val
                            wait_s = min(max(wait_s, 1.0), 4.0)
                            logger.info(
                                f"CDSE PNG HTTP {resp.status_code} for {cache_key} "
                                f"(attempt {attempt + 1}/3); retrying in {wait_s:.1f}s"
                            )
                            await asyncio.sleep(wait_s)
                            continue
                        if resp.status_code >= 500:
                            _set_process_backoff(_CDSE_TOKEN_ERROR_BACKOFF_S, "upstream_unavailable")
                        elif resp.status_code == 429:
                            _set_process_backoff(_CDSE_RATE_LIMIT_BACKOFF_S, "upstream_unavailable")
                        logger.warning(
                            f"CDSE PNG request unavailable (HTTP {resp.status_code}) for {cache_key} after 3 attempts"
                        )
                        fut.set_result(None)
                        return None
                    resp.raise_for_status()
                    _set_process_backoff(0.0, "upstream_unavailable")
                    png_bytes = resp.content
                    break

        if not png_bytes:
            fut.set_result(None)
            return None

        cache[cache_key] = png_bytes
        cache.move_to_end(cache_key)
        while len(cache) > cache_max:
            cache.popitem(last=False)
        await asyncio.to_thread(_disk_cache_write, disk_path, png_bytes)

        fut.set_result(png_bytes)
        return png_bytes
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
            # Mark exception retrieved on the producer side so asyncio never logs
            # "Future exception was never retrieved" when there are no concurrent waiters.
            fut.exception()
        raise
    finally:
        in_flight.pop(flight_key, None)


async def fetch_sar_overlay_png(
    scene_id: str,
    acquired_at: datetime,
    bbox: tuple[float, float, float, float] = HORMUZ_BBOX,
    width: int = 2500,
    height: int = 1672,
) -> Optional[bytes]:
    """Render a speckle-filtered, orthorectified Sentinel-1 SAR RGBA PNG overlay in EPSG:3857."""
    return await _fetch_sar_png(
        cache=_SAR_OVERLAY_CACHE,
        cache_key=scene_id,
        cache_max=_SAR_OVERLAY_CACHE_MAX,
        acquired_at=acquired_at,
        bbox=bbox,
        width=width,
        height=height,
        speckle_window=3,
    )


async def fetch_sar_tile_png(
    scene_id: str,
    acquired_at: datetime,
    z: int,
    x: int,
    y: int,
    tile_size: int = 512,
) -> Optional[bytes]:
    """Render a high-resolution orthorectified Sentinel-1 SAR RGBA PNG slippy tile in EPSG:3857."""
    if not tile_intersects_bbox(z, x, y, HORMUZ_BBOX):
        return TRANSPARENT_1X1_PNG
    bbox_3857 = tile_xyz_to_bbox_3857(z, x, y)
    cache_key = f"{scene_id}:{z}:{x}:{y}:{tile_size}"
    # Keep native unblurred radar (speckle_window=0) when zoomed in (z >= 10, <= 68 m/px)
    # so ships on the map match the crisp popup chip; keep Lee 3x3 for wide overview tiles.
    speckle_window = 0 if z >= 10 else 3
    return await _fetch_sar_png(
        cache=_SAR_TILE_CACHE,
        cache_key=cache_key,
        cache_max=_SAR_TILE_CACHE_MAX,
        acquired_at=acquired_at,
        bbox_3857=bbox_3857,
        width=tile_size,
        height=tile_size,
        speckle_window=speckle_window,
    )


async def fetch_sar_chip_png(
    scene_id: str,
    acquired_at: datetime,
    lat: float,
    lon: float,
    radius_km: float = 2.0,
    size: int = 256,
) -> Optional[bytes]:
    """Render a native-resolution (~15 m/px) zoomed Sentinel-1 SAR verification chip around (lat, lon)."""
    dlat = radius_km / 111.32
    dlon = radius_km / max(111.32 * math.cos(math.radians(lat)), 1e-3)
    chip_bbox = (lon - dlon, lat - dlat, lon + dlon, lat + dlat)
    cache_key = f"{scene_id}:{lat:.4f}:{lon:.4f}:{radius_km:.1f}"
    return await _fetch_sar_png(
        cache=_SAR_CHIP_CACHE,
        cache_key=cache_key,
        cache_max=_SAR_CHIP_CACHE_MAX,
        acquired_at=acquired_at,
        bbox=chip_bbox,
        width=size,
        height=size,
        speckle_window=0,
    )



