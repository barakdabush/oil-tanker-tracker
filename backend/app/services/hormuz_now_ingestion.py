"""Open-data Strait of Hormuz live tanker position ingestion via hormuz.now (CC BY 4.0).

Fetches https://hormuz.now/api/snapshot?format=compact (no API key required)
covering 24°N–28.5°N, 54°E–59°E (~400+ live tankers) and normalizes tanker rows
into our shared AIS ingestion pipeline with ETag caching.
"""

import asyncio
import hashlib
import logging
import random
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Awaitable, Callable, Optional

import httpx

from app.config import settings
from app.utils.cargo import contradicts_hull
from app.utils.mmsi_mid import flag_from_mmsi, normalize_flag_code
from app.utils.port_zones import is_small_barge_or_harbor_craft
from app.utils.tanker_types import type_from_text

logger = logging.getLogger(__name__)

SYNTHETIC_MMSI_BASE = 990_000_000
SYNTHETIC_MMSI_MOD = 9_999_999
MAX_AGE_MINUTES = 360  # Ignore positions older than 6 hours
MAX_BACKOFF_SECONDS = 600
FORBIDDEN_BACKOFF_SECONDS = 600

_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]+")
_SHIP_PREFIX_RE = re.compile(
    r"^\s*(?:M(?:\s+|\s*[./-]\s*)[TV](?:[./-]|\s+)|M[TV](?:[./-]|\s+)|S(?:\s+|\s*[./-]\s*)T(?:[./-]|\s+)|TANKER\s+)+",
    re.IGNORECASE,
)


def normalize_vessel_name(name: Optional[str]) -> str:
    """Normalize a vessel name for cross-source matching (strip ship prefixes, keep upper alphanumerics)."""
    if not name:
        return ""
    upper = name.upper()
    stripped = _NON_ALNUM_RE.sub("", _SHIP_PREFIX_RE.sub("", upper)).strip()
    if len(stripped) >= 2:
        return stripped
    return _NON_ALNUM_RE.sub("", upper).strip()


def is_synthetic_mmsi(mmsi: Optional[int]) -> bool:
    """Return True if mmsi falls in the synthetic/surrogate 990M+ range."""
    return mmsi is not None and mmsi >= SYNTHETIC_MMSI_BASE


def are_lengths_compatible(
    length_a: Optional[float],
    length_b: Optional[float],
    *,
    min_tol_m: float = 20.0,
    rel_tol: float = 0.25,
) -> bool:
    """Return True if two vessel lengths are compatible (or if either length is unknown)."""
    if length_a is None or length_b is None or length_a <= 0 or length_b <= 0:
        return True
    return abs(length_a - length_b) <= max(min_tol_m, rel_tol * max(length_a, length_b))


def are_likely_same_vessel(
    mmsi_a: int,
    mmsi_b: int,
    *,
    imo_a: Optional[int] = None,
    imo_b: Optional[int] = None,
    name_a: Optional[str] = None,
    name_b: Optional[str] = None,
    length_a: Optional[float] = None,
    length_b: Optional[float] = None,
    dwt_a: Optional[float] = None,
    dwt_b: Optional[float] = None,
    flag_a: Optional[str] = None,
    flag_b: Optional[str] = None,
) -> bool:
    """Return True if two MMSI records almost certainly represent the same physical hull."""
    if mmsi_a == mmsi_b:
        return True
    if imo_a and imo_b and imo_a > 0 and imo_b > 0:
        return imo_a == imo_b

    norm_a = normalize_vessel_name(name_a)
    norm_b = normalize_vessel_name(name_b)

    if norm_a and norm_b and norm_a == norm_b:
        if are_lengths_compatible(length_a, length_b, min_tol_m=15.0, rel_tol=0.15):
            return True
        if (
            dwt_a is not None
            and dwt_b is not None
            and dwt_a > 0
            and dwt_b > 0
            and abs(dwt_a - dwt_b) <= max(500.0, 0.15 * max(dwt_a, dwt_b))
        ):
            fa = flag_from_mmsi(mmsi_a) or normalize_flag_code(flag_a)
            fb = flag_from_mmsi(mmsi_b) or normalize_flag_code(flag_b)
            if (is_synthetic_mmsi(mmsi_a) or is_synthetic_mmsi(mmsi_b)) and (
                not fa or not fb or fa == fb
            ):
                return True

    return False


def is_self_sts_pair(
    mmsi_a: int,
    mmsi_b: int,
    *,
    imo_a: Optional[int] = None,
    imo_b: Optional[int] = None,
    name_a: Optional[str] = None,
    name_b: Optional[str] = None,
    length_a: Optional[float] = None,
    length_b: Optional[float] = None,
    dwt_a: Optional[float] = None,
    dwt_b: Optional[float] = None,
    flag_a: Optional[str] = None,
    flag_b: Optional[str] = None,
) -> bool:
    """Return True if an STS pair represents the same vessel or a same-name hijacked duplicate."""
    if are_likely_same_vessel(
        mmsi_a,
        mmsi_b,
        imo_a=imo_a,
        imo_b=imo_b,
        name_a=name_a,
        name_b=name_b,
        length_a=length_a,
        length_b=length_b,
        dwt_a=dwt_a,
        dwt_b=dwt_b,
        flag_a=flag_a,
        flag_b=flag_b,
    ):
        return True

    norm_a = normalize_vessel_name(name_a)
    norm_b = normalize_vessel_name(name_b)
    if norm_a and norm_b and norm_a == norm_b:
        return True

    return False


def synthetic_mmsi_for_hormuz_id(ext_id: str) -> int:
    """Return a deterministic MMSI in the reserved 990M-999M range (outside ITU 200M-799M ship MMSIs)."""
    raw = str(ext_id).strip()
    if raw.isdigit():
        return SYNTHETIC_MMSI_BASE + (int(raw) % SYNTHETIC_MMSI_MOD)
    digest = int(hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8], 16)
    return SYNTHETIC_MMSI_BASE + (digest % SYNTHETIC_MMSI_MOD)


def _is_tanker_row(row: dict) -> bool:
    """Return True if a hormuz.now compact row represents a tanker."""
    cat = str(row.get("category") or "").lower()
    vtype = str(row.get("type") or "").lower()
    if cat == "tanker":
        return True
    if "tanker" in vtype or "oil" in vtype or "lng" in vtype or "lpg" in vtype:
        return True
    return False


def _infer_ais_ship_type(vtype: str) -> int:
    """Map hormuz.now descriptive vessel type to an AIS tanker code (80-89)."""
    t = (vtype or "").lower()
    if "chemical" in t:
        return 82
    if "lng" in t or "lpg" in t or "gas" in t:
        return 84
    if "crude" in t:
        return 80
    if "product" in t or "oil" in t:
        return 81
    return 80


def parse_hormuz_snapshot(payload: dict) -> list[dict]:
    """Parse a hormuz.now compact snapshot JSON into normalized tanker position dicts."""
    fields = payload.get("fields")
    rows = payload.get("rows")
    if not isinstance(fields, list) or not isinstance(rows, list):
        return []

    snap_ms = payload.get("t")
    if isinstance(snap_ms, (int, float)) and snap_ms > 1e12:
        snap_time = datetime.fromtimestamp(snap_ms / 1000.0, tz=timezone.utc)
    else:
        snap_time = datetime.now(timezone.utc)

    tankers: list[dict] = []
    for raw_row in rows:
        if not isinstance(raw_row, list) or len(raw_row) != len(fields):
            continue
        row = dict(zip(fields, raw_row))
        if not _is_tanker_row(row):
            continue

        ext_id = row.get("id")
        lat = row.get("lat")
        lon = row.get("lon")
        if ext_id is None or lat is None or lon is None:
            continue

        try:
            lat_f = float(lat)
            lon_f = float(lon)
        except (TypeError, ValueError):
            continue

        if not (-90.0 <= lat_f <= 90.0) or not (-180.0 <= lon_f <= 180.0):
            continue

        age_min = row.get("ageMin")
        try:
            age_f = float(age_min) if age_min is not None else 0.0
        except (TypeError, ValueError):
            age_f = 0.0

        if age_f < 0 or age_f > MAX_AGE_MINUTES:
            continue

        pos_time = snap_time - timedelta(minutes=age_f)

        speed = row.get("speed")
        course = row.get("course")
        heading = row.get("heading")
        length = row.get("length")
        beam = row.get("beam") if row.get("beam") is not None else row.get("width")
        dwt = row.get("dwt")
        try:
            length_f = float(length) if length is not None and float(length) > 0 else None
        except (TypeError, ValueError):
            length_f = None
        try:
            beam_f = float(beam) if beam is not None and float(beam) > 0 else None
        except (TypeError, ValueError):
            beam_f = None
        try:
            dwt_f = float(dwt) if dwt is not None and float(dwt) > 0 else None
        except (TypeError, ValueError):
            dwt_f = None

        if contradicts_hull(dwt_f, length_f, beam_f):
            dwt_f = None  # The feed mixed up two ships, or one of the two numbers is wrong
        if is_small_barge_or_harbor_craft(length_f, dwt_f, beam_f):
            continue

        flag = str(row.get("flag") or "").strip()
        if flag in ("--", ""):
            flag = None

        tankers.append({
            "ext_id": str(ext_id),
            "name": (str(row.get("name") or "").strip() or None),
            "lat": lat_f,
            "lon": lon_f,
            "speed": float(speed) if speed is not None else None,
            "course": float(course) if course is not None else None,
            "heading": float(heading) if heading is not None and float(heading) <= 360 else None,
            "ship_type": _infer_ais_ship_type(str(row.get("type") or "")),
            "tanker_type": type_from_text(str(row.get("type") or "")),
            "length": length_f,
            "dwt": dwt_f,
            "flag": flag[:10] if flag else None,
            "destination": (str(row.get("destination") or "").strip()[:255] or None),
            "timestamp": pos_time,
        })

    return tankers


def _parse_retry_after(header_value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into a non-negative delay in seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ref = now or datetime.now(timezone.utc)
        return max(0.0, (dt - ref).total_seconds())
    except (TypeError, ValueError):
        return None


def _compute_backoff(
    interval: int,
    consecutive_failures: int,
    retry_after: Optional[float] = None,
    max_backoff: int = MAX_BACKOFF_SECONDS,
) -> float:
    """Compute bounded exponential backoff with small positive jitter, respecting Retry-After."""
    exp_delay = min(float(interval) * (2 ** max(consecutive_failures - 1, 0)), float(max_backoff))
    if retry_after is not None:
        base = max(exp_delay, min(retry_after, float(max_backoff)))
    else:
        base = exp_delay
    jitter = random.uniform(0.0, min(5.0, base * 0.1))
    return min(base + jitter, float(max_backoff))


async def poll_hormuz_now_forever(
    on_snapshot: Callable[[list[dict]], Awaitable[None]],
) -> None:
    """Continuously poll hormuz.now live snapshot with ETag caching and exponential backoff."""
    url = settings.HORMUZ_NOW_SNAPSHOT_URL
    interval = max(20, int(settings.HORMUZ_NOW_POLL_SECONDS))
    etag: Optional[str] = None
    consecutive_failures = 0
    headers_base = {
        "User-Agent": "OilTankerTracker/1.0 (https://github.com/barakdabush/oil-tanker-tracker)",
        "Accept": "application/json",
    }

    logger.info(f"Starting hormuz.now live tanker poller ({url}, every {interval}s)")

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        while True:
            headers = dict(headers_base)
            if etag:
                headers["If-None-Match"] = etag

            try:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 304:
                    consecutive_failures = 0
                    await asyncio.sleep(interval)
                    continue

                resp.raise_for_status()
                payload = resp.json()
                tankers = parse_hormuz_snapshot(payload)
            except httpx.HTTPStatusError as e:
                consecutive_failures += 1
                status = e.response.status_code if e.response is not None else None
                reason = (
                    f" ({e.response.reason_phrase})"
                    if e.response is not None and e.response.reason_phrase
                    else ""
                )
                retry_after = (
                    _parse_retry_after(e.response.headers.get("retry-after"))
                    if e.response is not None
                    else None
                )
                if status in (401, 403):
                    # hormuz.now is a public keyless endpoint; back off aggressively rather than
                    # permanently killing the poller on a transient CDN/WAF 403.
                    delay = min(
                        max(float(FORBIDDEN_BACKOFF_SECONDS), retry_after or 0.0),
                        float(MAX_BACKOFF_SECONDS),
                    )
                    logger.warning(
                        f"hormuz.now snapshot returned HTTP {status}{reason} "
                        f"(attempt {consecutive_failures}). Backing off for {delay:.1f}s..."
                    )
                else:
                    delay = _compute_backoff(interval, consecutive_failures, retry_after=retry_after)
                    log_fn = logger.info if consecutive_failures < 3 else logger.warning
                    log_fn(
                        f"hormuz.now snapshot returned HTTP {status or 'unknown'}{reason} "
                        f"(attempt {consecutive_failures}). Retrying in {delay:.1f}s..."
                    )
                await asyncio.sleep(delay)
                continue
            except httpx.RequestError as e:
                consecutive_failures += 1
                delay = _compute_backoff(interval, consecutive_failures)
                log_fn = logger.info if consecutive_failures < 3 else logger.warning
                log_fn(
                    f"hormuz.now request failed ({e.__class__.__name__}: {e}; "
                    f"attempt {consecutive_failures}). Retrying in {delay:.1f}s..."
                )
                await asyncio.sleep(delay)
                continue
            except (ValueError, TypeError) as e:
                consecutive_failures += 1
                delay = _compute_backoff(interval, consecutive_failures)
                logger.warning(
                    f"hormuz.now response parsing failed ({e.__class__.__name__}: {e}; "
                    f"attempt {consecutive_failures}). Retrying in {delay:.1f}s..."
                )
                await asyncio.sleep(delay)
                continue

            # Run downstream ingestion outside the HTTP/parsing guard so internal bugs propagate.
            if tankers:
                await on_snapshot(tankers)

            # Commit ETag and reset backoff only after parsing and ingestion succeed.
            if resp.headers.get("etag"):
                etag = resp.headers["etag"]
            consecutive_failures = 0

            await asyncio.sleep(interval)
