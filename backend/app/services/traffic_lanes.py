"""Most common paths of the ships that are shown ("traffic lanes").

Every vessel's track over the window is laid on a grid and the tracks are summed:
a cell's score is how many *distinct* vessels passed through it. Cells many vessels
share are the common lanes.

How a track becomes cells:

* Only moving positions count (speed >= ``min_speed_kn`` or unknown), so anchorages
  and berths do not show up as lanes.
* Consecutive positions of a vessel form a segment. The segment is sampled every
  half cell, so a ship that reports every 30 minutes still paints a continuous line.
* Segments that cannot be a real passage are dropped: a gap longer than
  ``max_gap_hours`` (AIS off, the straight line would cut across land), an implied
  speed over ``max_speed_kn`` (a jump, often GNSS spoofing), a jump over
  ``max_segment_deg``, or one that crosses the antimeridian.

Counting distinct vessels, not positions, keeps one ship that reports every minute
from outweighing twenty that report every half hour.

The query scans weeks of positions, so results are cached per parameter set and
refreshed in the background once stale.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 3600.0


# Zoomed in, the 0.2-degree world grid shows up as blocks instead of lanes. The map
# then asks for tiles of the area on screen on a finer grid, one level per zoom band
# so a cell stays a few pixels wide: tile size (degrees) -> its cell size.
DETAIL_LEVELS: dict[int, float] = {20: 0.1, 10: 0.05, 5: 0.025, 2: 0.0125, 1: 0.005}
DETAIL_TILE_DEG = 5  # default tile size
DETAIL_CELL_DEG = DETAIL_LEVELS[DETAIL_TILE_DEG]
# Positions this far outside a tile are still read, so segments that cross its edge
# paint the cells inside it.
DETAIL_MARGIN_DEG = 1.0
# Tiles are computed on demand as people pan; cap how many scans run at once.
DETAIL_MAX_CONCURRENT = 2
MAX_CACHE_ENTRIES = 400
# Bound the cache's memory too: a busy 20-degree tile can hold thousands of cells.
MAX_CACHED_CELLS = 400_000


@dataclass(frozen=True)
class LaneParams:
    days: int = 14
    cell_deg: float = 0.2
    # South-west corner and size of a detail tile; None for the whole world.
    tile_lat: int | None = None
    tile_lon: int | None = None
    tile_size: int = DETAIL_TILE_DEG
    min_vessels: int = 3
    max_cells: int = 15000
    min_speed_kn: float = 2.0
    max_speed_kn: float = 35.0
    max_gap_hours: float = 12.0
    max_segment_deg: float = 6.0


_LANES_SQL = """
WITH pts AS (
    SELECT mmsi, time, latitude AS lat, longitude AS lon,
           lag(latitude)  OVER w AS plat,
           lag(longitude) OVER w AS plon,
           lag(time)      OVER w AS ptime
    FROM vessel_positions
    WHERE time >= :since
      AND latitude BETWEEN -85 AND 85
      AND longitude BETWEEN -180 AND 180
      AND (speed IS NULL OR speed >= :min_speed)
      AND mmsi IN (SELECT v.mmsi FROM vessels v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE})
      {pts_bbox}
    WINDOW w AS (PARTITION BY mmsi ORDER BY time)
),
seg AS (
    SELECT mmsi, plat, plon,
           lat - plat AS dlat,
           lon - plon AS dlon,
           greatest(1, ceil(greatest(abs(lat - plat), abs(lon - plon)) / (:cell / 2.0)))::int AS n
    FROM pts
    WHERE plat IS NOT NULL
      AND time - ptime <= make_interval(secs => :max_gap_s)
      AND abs(lon - plon) <= :max_seg
      AND abs(lat - plat) <= :max_seg
      -- implied speed (nm/h); a 3-minute floor on the gap avoids dividing by ~0
      AND 60.0 * sqrt(power(lat - plat, 2) + power((lon - plon) * cos(radians((lat + plat) / 2.0)), 2))
          <= :max_speed * greatest(extract(epoch FROM time - ptime) / 3600.0, 0.05)
),
samples AS (
    SELECT s.mmsi,
           floor((s.plat + s.dlat * k::float8 / s.n) / :cell) AS gy,
           floor((s.plon + s.dlon * k::float8 / s.n) / :cell) AS gx
    FROM seg s, generate_series(0, s.n) AS k
)
SELECT gy, gx, count(DISTINCT mmsi) AS vessels
FROM samples
{cell_bbox}
GROUP BY gy, gx
HAVING count(DISTINCT mmsi) >= :min_vessels
ORDER BY vessels DESC
LIMIT :max_cells
"""

LANES_SQL = text(_LANES_SQL.format(COMMERCIAL_TANKER_SQL_PREDICATE=COMMERCIAL_TANKER_SQL_PREDICATE, pts_bbox="", cell_bbox=""))
LANES_TILE_SQL = text(
    _LANES_SQL.format(
        COMMERCIAL_TANKER_SQL_PREDICATE=COMMERCIAL_TANKER_SQL_PREDICATE,
        pts_bbox="AND latitude BETWEEN CAST(:s AS float8) - CAST(:margin AS float8)"
        " AND CAST(:n AS float8) + CAST(:margin AS float8)\n"
        "      AND longitude BETWEEN CAST(:w AS float8) - CAST(:margin AS float8)"
        " AND CAST(:e AS float8) + CAST(:margin AS float8)",
        # Cell indices inside the tile; the tiny epsilon keeps float rounding of
        # e.g. 25 / 0.025 from pulling the neighbouring row in.
        cell_bbox="WHERE gy >= floor(CAST(:s AS float8) / :cell + 1e-9)"
        " AND gy < floor(CAST(:n AS float8) / :cell + 1e-9)\n"
        "  AND gx >= floor(CAST(:w AS float8) / :cell + 1e-9)"
        " AND gx < floor(CAST(:e AS float8) / :cell + 1e-9)",
    )
)


def build_response(rows: list[Any], p: LaneParams, generated_at: datetime) -> dict:
    """Shape grid rows (gy, gx, vessels) into the API response."""
    cells = [
        {
            "lat": round(float(r.gy) * p.cell_deg, 4),
            "lon": round(float(r.gx) * p.cell_deg, 4),
            "vessels": int(r.vessels),
        }
        for r in rows
    ]
    counts = sorted((c["vessels"] for c in cells), reverse=True)
    return {
        "generated_at": generated_at.isoformat(),
        "days": p.days,
        "cell_deg": p.cell_deg,
        "min_vessels": p.min_vessels,
        "max_vessels": counts[0] if counts else 0,
        # 90th percentile: the frontend scales colours to this so one jammed strait
        # does not wash every other lane out to the faintest shade.
        "p90_vessels": counts[len(counts) // 10] if counts else 0,
        "truncated": len(cells) >= p.max_cells,
        "tile": None if p.tile_lat is None else {"lat": p.tile_lat, "lon": p.tile_lon, "size": p.tile_size},
        "cells": cells,
    }


_cache: dict[LaneParams, tuple[float, dict]] = {}
# One lock per parameter set: concurrent requests for the same window share one scan,
# while a quick 7-day request never queues behind a slow 30-day one.
_locks: dict[LaneParams, asyncio.Lock] = {}


def _lock_for(p: LaneParams) -> asyncio.Lock:
    return _locks.setdefault(p, asyncio.Lock())
_refreshing: set[LaneParams] = set()
_detail_slots = asyncio.Semaphore(DETAIL_MAX_CONCURRENT)


def _store(p: LaneParams, result: dict) -> None:
    _cache[p] = (time.monotonic(), result)
    # Tiles pile up as people pan; drop the oldest past either bound.
    total = sum(len(v[1]["cells"]) for v in _cache.values())
    for old in sorted(_cache, key=lambda k: _cache[k][0]):
        if len(_cache) <= MAX_CACHE_ENTRIES and total <= MAX_CACHED_CELLS:
            break
        if old == p:
            continue
        total -= len(_cache.pop(old)[1]["cells"])
        _locks.pop(old, None)


async def compute_traffic_lanes(db: AsyncSession, p: LaneParams) -> dict:
    now = datetime.now(timezone.utc)
    params: dict[str, Any] = {
        "since": now - timedelta(days=p.days),
        "cell": p.cell_deg,
        "min_speed": p.min_speed_kn,
        "max_speed": p.max_speed_kn,
        "max_gap_s": p.max_gap_hours * 3600.0,
        "max_seg": p.max_segment_deg,
        "min_vessels": p.min_vessels,
        "max_cells": p.max_cells,
    }
    if p.tile_lat is None:
        rows = (await db.execute(LANES_SQL, params)).all()
    else:
        params.update(
            s=float(p.tile_lat),
            n=float(p.tile_lat + p.tile_size),
            w=float(p.tile_lon),
            e=float(p.tile_lon + p.tile_size),
            margin=DETAIL_MARGIN_DEG,
        )
        async with _detail_slots:
            rows = (await db.execute(LANES_TILE_SQL, params)).all()
    result = build_response(rows, p, now)
    _store(p, result)
    return result


async def _refresh_in_background(p: LaneParams) -> None:
    from app.database import async_session

    try:
        async with _lock_for(p):
            async with async_session() as db:
                await compute_traffic_lanes(db, p)
    except Exception:
        logger.exception("traffic lanes refresh failed for %s", p)
    finally:
        _refreshing.discard(p)


async def get_traffic_lanes(db: AsyncSession, p: LaneParams) -> dict:
    """Lane grid for ``p``.

    The first request computes it (the scan takes seconds on weeks of positions).
    After that the cached grid is served at once; when it is older than the TTL it is
    still served while a background task recomputes it.
    """
    hit = _cache.get(p)
    if hit:
        if time.monotonic() - hit[0] >= CACHE_TTL_SECONDS and p not in _refreshing:
            _refreshing.add(p)
            asyncio.create_task(_refresh_in_background(p))
        return hit[1]
    async with _lock_for(p):
        hit = _cache.get(p)  # another request may have filled it while we waited
        if hit:
            return hit[1]
        return await compute_traffic_lanes(db, p)
