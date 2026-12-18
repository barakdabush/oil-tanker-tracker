"""Satellite imagery lookup for re-validating a ship-to-ship (STS) transfer.

Given an STS event, find every Copernicus satellite pass whose acquisition time falls
strictly inside the event window (``start_time`` → ``end_time``, or now while the event
is still ongoing) and whose footprint covers the transfer location:

* Sentinel-1 GRD (C-band radar, ~10 m pixels): sees through cloud and at night; two
  tankers moored together show up as one or two bright elongated returns.
* Sentinel-2 L2A (optical true colour, 10 m): a real photo, but only in daylight and
  without cloud; ``cloud_cover`` tells how usable the tile is.

Catalog discovery uses the public CDSE OData catalogue (no credentials). Rendering a
chip uses the Sentinel Hub Process API (needs CDSE_CLIENT_ID / CDSE_CLIENT_SECRET) via
the shared rate-limited fetcher in ``sentinel1_sar_detector``.

For each pass we also interpolate both vessels' AIS positions at the acquisition time,
centre the chip on them, and return where each one should sit in the picture, so the
user can compare what AIS claims against what the satellite saw.
"""

from __future__ import annotations

import logging
import math
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vessel import VesselPosition
from app.services.sentinel1_sar_detector import (
    CDSE_CATALOG_URL,
    _fetch_sar_png,
    _parse_cdse_timestamp,
)

logger = logging.getLogger(__name__)

MISSION_S1 = "sentinel-1"
MISSION_S2 = "sentinel-2"

DEFAULT_CHIP_RADIUS_KM = 1.5
CHIP_SIZE_PX = 512
# AIS samples further than this from the overpass are too stale to place a marker.
AIS_MAX_GAP = timedelta(hours=3)
# How far before/after the STS window to look for the nearest context pass.
NEARBY_DEFAULT_DAYS = 3
NEARBY_MAX_DAYS = 10

SENTINEL2_TRUE_COLOR_EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: [{ bands: ["B02", "B03", "B04", "dataMask"] }],
    output: { bands: 4, sampleType: "UINT8" }
  };
}
function tone(v) {
  // Brighten dark sea scenes, compress highlights so white hulls and decks keep detail.
  var x = Math.max(0, v * 3.2);
  return Math.round(255 * Math.min(1, Math.pow(x, 0.85)));
}
function evaluatePixel(s) {
  if (s.dataMask === 0) return [0, 0, 0, 0];
  return [tone(s.B04), tone(s.B03), tone(s.B02), 255];
}
"""

_PASSES_CACHE_MAX = 128
_PASSES_CACHE: OrderedDict[str, tuple[float, list[dict]]] = OrderedDict()
_PASSES_TTL_FINISHED_S = 6 * 3600.0
_PASSES_TTL_ONGOING_S = 20 * 60.0

_STS_CHIP_CACHE_MAX = 64
_STS_CHIP_CACHE: OrderedDict[str, bytes] = OrderedDict()


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def build_catalog_filter(mission: str, lat: float, lon: float, start: datetime, end: datetime) -> str:
    """OData filter for passes of ``mission`` covering (lat, lon) acquired within [start, end]."""
    if mission == MISSION_S1:
        product = (
            "Collection/Name eq 'SENTINEL-1' "
            "and contains(Name,'_IW_') and contains(Name,'_GRD')"
        )
    elif mission == MISSION_S2:
        product = "Collection/Name eq 'SENTINEL-2' and contains(Name,'MSIL2A')"
    else:
        raise ValueError(f"Unknown mission {mission!r}")
    return (
        f"{product} "
        f"and ContentDate/Start ge {_iso(start)} "
        f"and ContentDate/Start le {_iso(end)} "
        f"and OData.CSC.Intersects(area=geography'SRID=4326;POINT({lon:.5f} {lat:.5f})')"
    )


def _cloud_cover(item: dict) -> Optional[float]:
    for att in item.get("Attributes") or []:
        if att.get("Name") == "cloudCover":
            try:
                return float(att.get("Value"))
            except (TypeError, ValueError):
                return None
    return None


def parse_catalog_items(
    items: list[dict], mission: str, start: datetime, end: datetime
) -> list[dict]:
    """Turn CDSE OData products into pass dicts, keeping only acquisitions inside the window.

    Sentinel-2 splits one overpass into several overlapping 100 km tiles, and CDSE can
    list re-processed copies of the same Sentinel-1 slice, so passes are de-duplicated
    per satellite and acquisition minute (keeping the least cloudy copy).
    """
    start_u, end_u = _utc(start), _utc(end)
    best: dict[tuple[str, str], dict] = {}
    for item in items:
        name = item.get("Name")
        acquired = _parse_cdse_timestamp((item.get("ContentDate") or {}).get("Start"))
        if not name or acquired is None:
            continue
        acquired = _utc(acquired)
        if acquired < start_u or acquired > end_u:
            continue  # the image must come from the STS period itself
        satellite = name.split("_")[0][:8] if "_" in name else mission.upper()
        cloud = _cloud_cover(item) if mission == MISSION_S2 else None
        record = {
            "product_id": name[:200],
            "mission": mission,
            "satellite": satellite,
            "acquired_at": acquired,
            "cloud_cover": cloud,
        }
        key = (satellite, acquired.strftime("%Y%m%dT%H%M"))
        prev = best.get(key)
        if prev is None or (
            cloud is not None and (prev["cloud_cover"] is None or cloud < prev["cloud_cover"])
        ):
            best[key] = record
    return sorted(best.values(), key=lambda r: r["acquired_at"])


async def _query_mission(
    client: httpx.AsyncClient,
    mission: str,
    lat: float,
    lon: float,
    start: datetime,
    end: datetime,
    *,
    order: str = "asc",
    top: int = 100,
) -> list[dict]:
    params = {
        "$filter": build_catalog_filter(mission, lat, lon, start, end),
        "$orderby": f"ContentDate/Start {order}",
        "$top": str(top),
        "$expand": "Attributes",
    }
    resp = await client.get(CDSE_CATALOG_URL, params=params)
    resp.raise_for_status()
    items = resp.json().get("value") or []
    return parse_catalog_items(items, mission, start, end)


async def search_passes(
    lat: float, lon: float, start: datetime, end: datetime, *, timeout: float = 25.0
) -> list[dict]:
    """Query the public CDSE catalogue for S1 + S2 passes over (lat, lon) during [start, end]."""
    passes: list[dict] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for mission in (MISSION_S1, MISSION_S2):
            passes.extend(await _query_mission(client, mission, lat, lon, start, end))
    for p in passes:
        p["relation"] = "during"
    passes.sort(key=lambda r: r["acquired_at"])
    return passes


async def search_nearby_passes(
    lat: float,
    lon: float,
    start: datetime,
    end: datetime,
    *,
    days: int = NEARBY_DEFAULT_DAYS,
    ongoing: bool = False,
    now: Optional[datetime] = None,
    timeout: float = 25.0,
) -> list[dict]:
    """Nearest pass of each mission just before the STS window and just after it.

    These are context only (``relation`` "before" / "after"): they were NOT taken during
    the transfer. Looks back/forward at most ``days``. No "after" search while ongoing.
    """
    start_u, end_u = _utc(start), _utc(end)
    now_u = _utc(now) if now else datetime.now(timezone.utc)
    lookaround = timedelta(days=days)
    out: list[dict] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for mission in (MISSION_S1, MISSION_S2):
            before = await _query_mission(
                client, mission, lat, lon,
                start_u - lookaround, start_u - timedelta(seconds=1),
                order="desc", top=20,
            )
            if before:
                p = before[-1]  # parse sorts ascending: the last one is closest to the start
                p["relation"] = "before"
                out.append(p)
            after_end = min(end_u + lookaround, now_u)
            if not ongoing and after_end > end_u:
                after = await _query_mission(
                    client, mission, lat, lon,
                    end_u + timedelta(seconds=1), after_end,
                    order="asc", top=20,
                )
                if after:
                    p = after[0]
                    p["relation"] = "after"
                    out.append(p)
    out.sort(key=lambda r: r["acquired_at"])
    return out


async def _cached(cache_key: str, ongoing: bool, producer) -> list[dict]:
    now = time.monotonic()
    hit = _PASSES_CACHE.get(cache_key)
    ttl = _PASSES_TTL_ONGOING_S if ongoing else _PASSES_TTL_FINISHED_S
    if hit is not None and now - hit[0] < ttl:
        _PASSES_CACHE.move_to_end(cache_key)
        return hit[1]
    passes = await producer()
    _PASSES_CACHE[cache_key] = (now, passes)
    _PASSES_CACHE.move_to_end(cache_key)
    while len(_PASSES_CACHE) > _PASSES_CACHE_MAX:
        _PASSES_CACHE.popitem(last=False)
    return passes


async def cached_search_passes(
    cache_key: str, lat: float, lon: float, start: datetime, end: datetime, ongoing: bool
) -> list[dict]:
    return await _cached(cache_key, ongoing, lambda: search_passes(lat, lon, start, end))


async def cached_search_nearby_passes(
    cache_key: str, lat: float, lon: float, start: datetime, end: datetime, ongoing: bool, days: int
) -> list[dict]:
    return await _cached(
        f"{cache_key}:nearby{days}",
        ongoing,
        lambda: search_nearby_passes(lat, lon, start, end, days=days, ongoing=ongoing),
    )


def interpolate_position(
    before: Optional[tuple[datetime, float, float]],
    after: Optional[tuple[datetime, float, float]],
    at: datetime,
) -> Optional[dict]:
    """Linearly interpolate an AIS position at ``at`` from the samples either side of it."""
    at = _utc(at)
    cands = [p for p in (before, after) if p is not None and abs(_utc(p[0]) - at) <= AIS_MAX_GAP]
    if not cands:
        return None
    if before is not None and after is not None and len(cands) == 2:
        t0, t1 = _utc(before[0]), _utc(after[0])
        span = (t1 - t0).total_seconds()
        f = 0.0 if span <= 0 else min(1.0, max(0.0, (at - t0).total_seconds() / span))
        lat = before[1] + (after[1] - before[1]) * f
        lon = before[2] + (after[2] - before[2]) * f
        gap = min(abs(at - t0), abs(t1 - at))
        return {"lat": lat, "lon": lon, "sample_gap_min": round(gap.total_seconds() / 60.0, 1),
                "interpolated": span > 0}
    t, lat, lon = cands[0]
    return {"lat": lat, "lon": lon,
            "sample_gap_min": round(abs(_utc(t) - at).total_seconds() / 60.0, 1),
            "interpolated": False}


async def ais_position_at(db: AsyncSession, mmsi: int, at: datetime) -> Optional[dict]:
    """AIS position of ``mmsi`` at ``at`` (interpolated between the nearest samples, ≤3 h away)."""
    at = _utc(at)
    before_row = (
        await db.execute(
            select(VesselPosition.time, VesselPosition.latitude, VesselPosition.longitude)
            .where(VesselPosition.mmsi == mmsi, VesselPosition.time <= at,
                   VesselPosition.time >= at - AIS_MAX_GAP)
            .order_by(VesselPosition.time.desc())
            .limit(1)
        )
    ).first()
    after_row = (
        await db.execute(
            select(VesselPosition.time, VesselPosition.latitude, VesselPosition.longitude)
            .where(VesselPosition.mmsi == mmsi, VesselPosition.time > at,
                   VesselPosition.time <= at + AIS_MAX_GAP)
            .order_by(VesselPosition.time.asc())
            .limit(1)
        )
    ).first()
    return interpolate_position(
        tuple(before_row) if before_row else None,
        tuple(after_row) if after_row else None,
        at,
    )


def chip_bbox(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    """(min_lon, min_lat, max_lon, max_lat) square of half-width ``radius_km`` around a point."""
    dlat = radius_km / 111.32
    dlon = radius_km / max(111.32 * math.cos(math.radians(lat)), 1e-3)
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def _merc_y(lat: float) -> float:
    lat = max(min(lat, 85.0), -85.0)
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def position_in_chip(
    lat: float, lon: float, bbox: tuple[float, float, float, float]
) -> tuple[float, float]:
    """Fractional (x, y) of a point inside a chip rendered in Web Mercator (0,0 = top-left)."""
    min_lon, min_lat, max_lon, max_lat = bbox
    x = (lon - min_lon) / (max_lon - min_lon)
    y = (_merc_y(max_lat) - _merc_y(lat)) / (_merc_y(max_lat) - _merc_y(min_lat))
    return x, y


def chip_center(
    event_lat: Optional[float], event_lon: Optional[float], positions: list[Optional[dict]]
) -> Optional[tuple[float, float]]:
    """Centre the chip between both vessels when AIS places them; else on the event location."""
    known = [p for p in positions if p is not None]
    if len(known) == 2 and _approx_km(known[0], known[1]) <= 3.0:
        return ((known[0]["lat"] + known[1]["lat"]) / 2, (known[0]["lon"] + known[1]["lon"]) / 2)
    if event_lat is not None and event_lon is not None:
        return (event_lat, event_lon)
    if known:
        return (known[0]["lat"], known[0]["lon"])
    return None


def _approx_km(a: dict, b: dict) -> float:
    dlat = (a["lat"] - b["lat"]) * 111.32
    dlon = (a["lon"] - b["lon"]) * 111.32 * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return math.hypot(dlat, dlon)


async def fetch_sts_chip_png(
    pass_: dict, center_lat: float, center_lon: float, radius_km: float
) -> Optional[bytes]:
    """Render the chip for one pass: SAR backscatter (S1) or true colour (S2)."""
    bbox = chip_bbox(center_lat, center_lon, radius_km)
    cache_key = f"{pass_['product_id']}:{center_lat:.4f}:{center_lon:.4f}:{radius_km:.2f}"
    if pass_["mission"] == MISSION_S2:
        return await _fetch_sar_png(
            cache=_STS_CHIP_CACHE,
            cache_key=cache_key,
            cache_max=_STS_CHIP_CACHE_MAX,
            acquired_at=pass_["acquired_at"],
            bbox=bbox,
            width=CHIP_SIZE_PX,
            height=CHIP_SIZE_PX,
            data_type="sentinel-2-l2a",
            evalscript=SENTINEL2_TRUE_COLOR_EVALSCRIPT,
        )
    return await _fetch_sar_png(
        cache=_STS_CHIP_CACHE,
        cache_key=cache_key,
        cache_max=_STS_CHIP_CACHE_MAX,
        acquired_at=pass_["acquired_at"],
        bbox=bbox,
        width=CHIP_SIZE_PX,
        height=CHIP_SIZE_PX,
        speckle_window=0,
    )
