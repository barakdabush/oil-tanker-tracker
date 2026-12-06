"""Ship-to-Ship (STS) transfer detection engine.

Detects when two tankers meet in open water to transfer oil — a common
method to obscure oil origin in sanctioned trade. Uses proximity analysis
combined with speed and draft change monitoring.
"""

import asyncio
import logging
import math
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import select, and_, or_, func

from app.config import settings
from app.database import async_session
from app.models import Vessel, STSEvent, Port, AISGap
from app.services.hormuz_now_ingestion import is_self_sts_pair
from app.utils.geo import haversine_km
from app.utils.mmsi_mid import is_mmsi_flag_compatible
from app.utils.port_zones import (
    ParsedZone,
    commercial_tanker_filter,
    parse_geojson_zone,
    point_in_zone,
)

logger = logging.getLogger(__name__)


# Track ongoing STS encounters: key = frozenset({mmsi_a, mmsi_b})
_active_encounters: dict[frozenset, dict] = {}

# Lazily built 1-degree spatial grid of non-anchorage global UN/LOCODE ports
_unlocode_port_grid: Optional[dict[tuple[int, int], list[tuple[float, float]]]] = None
_unlocode_port_coords: Optional[list[tuple[float, float]]] = None


def _get_unlocode_port_index() -> tuple[dict[tuple[int, int], list[tuple[float, float]]], list[tuple[float, float]]]:
    """Build and cache a 1-degree spatial grid of non-anchorage UN/LOCODE ports."""
    global _unlocode_port_grid, _unlocode_port_coords
    if _unlocode_port_grid is not None and _unlocode_port_coords is not None:
        return _unlocode_port_grid, _unlocode_port_coords

    from app.services.destination_resolver import load_ports_from_file

    grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
    coords: list[tuple[float, float]] = []
    for p in load_ports_from_file():
        if p.is_anchorage:
            continue
        pt = (p.latitude, p.longitude)
        coords.append(pt)
        key = (math.floor(p.latitude), math.floor(p.longitude))
        grid.setdefault(key, []).append(pt)

    _unlocode_port_grid = grid
    _unlocode_port_coords = coords
    return grid, coords


def nearest_unlocode_port_km(lat: float, lon: float) -> float:
    """Return distance in km to the nearest non-anchorage global UN/LOCODE port."""
    grid, all_coords = _get_unlocode_port_index()
    if not all_coords:
        return float("inf")

    lat_cell = math.floor(lat)
    lon_cell = math.floor(lon)
    # Check 3x3 surrounding 1-degree cells (covers >= 111km N/S; handle +/-180 wrap)
    min_dist = float("inf")
    for dlat in (-1, 0, 1):
        for dlon in (-1, 0, 1):
            lc = lon_cell + dlon
            if lc < -180:
                lc += 360
            elif lc >= 180:
                lc -= 360
            for plat, plon in grid.get((lat_cell + dlat, lc), ()):
                d = haversine_km(lat, lon, plat, plon)
                if d < min_dist:
                    min_dist = d

    if min_dist < float("inf"):
        return min_dist

    # Open-ocean fallback if no port exists within surrounding 1-degree cells
    for plat, plon in all_coords:
        d = haversine_km(lat, lon, plat, plon)
        if d < min_dist:
            min_dist = d
    return min_dist


def is_in_or_near_port(
    lat: float,
    lon: float,
    *,
    oil_ports: Optional[list[tuple[float, float]]] = None,
    port_zones: Optional[list[tuple[Optional[ParsedZone], Optional[ParsedZone]]]] = None,
) -> tuple[bool, float]:
    """Check whether (lat, lon) lies inside a port zone or too close to any port.

    Returns ``(is_near_port, min_port_dist_km)`` where ``min_port_dist_km`` is
    the true minimum distance to either a curated oil terminal or any global
    non-anchorage UN/LOCODE port.
    """
    min_oil_dist = float("inf")
    if oil_ports:
        for plat, plon in oil_ports:
            d = haversine_km(lat, lon, plat, plon)
            if d < min_oil_dist:
                min_oil_dist = d

    min_unlocode_dist = nearest_unlocode_port_km(lat, lon)
    min_dist = min(min_oil_dist, min_unlocode_dist)

    if port_zones:
        for berth_zone, anch_zone in port_zones:
            if point_in_zone(lon, lat, berth_zone) or point_in_zone(lon, lat, anch_zone):
                return True, min_dist

    if min_oil_dist < settings.STS_PORT_DISTANCE_KM:
        return True, min_dist

    if min_unlocode_dist < settings.STS_UNLOCODE_PORT_DISTANCE_KM:
        return True, min_dist

    return False, min_dist


def is_sts_proximity(dist_m: float) -> bool:
    """True only when two vessels are hull-to-hull close (a few tens of metres)."""
    return dist_m < settings.STS_PROXIMITY_M


class STSDetector:
    """Detects ship-to-ship transfer events between tankers."""

    async def run_periodic(self):
        """Run STS detection every 10 minutes."""
        while True:
            try:
               await self.detect()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"STS detection error: {e}")
            await asyncio.sleep(600)  # 10 minutes

    async def detect(self):
        """Find tanker pairs in close proximity far from ports."""
        start_time = time.time()
        stats = {"encounters": 0, "confirmed": 0}
        async with async_session() as session:
            # Get all commercial tanker vessels with recent positions that are nearly stationary
            cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
            vessels_q = select(Vessel).where(
                and_(
                    Vessel.ship_type.in_(settings.AIS_TANKER_TYPES),
                    commercial_tanker_filter(Vessel),
                    Vessel.last_seen > cutoff,
                    Vessel.last_lat.isnot(None),
                    Vessel.last_lon.isnot(None),
                )
            )
            result = await session.execute(vessels_q)
            vessels = result.scalars().all()

            # Load curated oil ports + PostGIS berth/anchorage zone polygons
            port_rows = (
                await session.execute(
                    select(
                        Port.latitude,
                        Port.longitude,
                        func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
                        func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
                    )
                )
            ).all()
            oil_ports = [(r.latitude, r.longitude) for r in port_rows if r.latitude is not None and r.longitude is not None]
            port_zones = [
                (
                    parse_geojson_zone(r.berth_geojson) if r.berth_geojson else None,
                    parse_geojson_zone(r.anchorage_geojson) if r.anchorage_geojson else None,
                )
                for r in port_rows
                if r.berth_geojson or r.anchorage_geojson
            ]

            # Find pairs of tankers alongside each other (within STS_PROXIMITY_M)
            slow_vessels = [
                v
                for v in vessels
                if (v.last_speed or 0) < 3
                and not (
                    getattr(v, "last_source", None) == "hormuz_now"
                    and not is_mmsi_flag_compatible(v.mmsi, getattr(v, "flag", None))
                )
            ]

            found_pairs = set()

            # --- O(N) Spatial Grid Optimization ---
            # Group vessels into ~1.1km integer buckets (1/100th of a degree)
            # This turns a ~80M connection check into fewer than ~2000!
            grid = {}
            for v in slow_vessels:
                if v.last_lat is None or v.last_lon is None:
                    continue
                lat_idx = int(v.last_lat * 100)
                lon_idx = int(v.last_lon * 100)
                grid.setdefault((lat_idx, lon_idx), []).append(v)
            
            for (lat_idx, lon_idx), cell_vessels in grid.items():
                # Check current cell and 8 adjacent cells to catch border interactions
                for dlat in (-1, 0, 1):
                    for dlon in (-1, 0, 1):
                        adj_cell = (lat_idx + dlat, lon_idx + dlon)
                        if adj_cell not in grid:
                            continue
                            
                        for va in cell_vessels:
                            for vb in grid[adj_cell]:
                                if va.mmsi >= vb.mmsi:
                                    continue  # Ensure we only check each combo once

                                if is_self_sts_pair(
                                    va.mmsi,
                                    vb.mmsi,
                                    imo_a=va.imo,
                                    imo_b=vb.imo,
                                    name_a=va.name,
                                    name_b=vb.name,
                                    length_a=va.length,
                                    length_b=vb.length,
                                    dwt_a=getattr(va, "dwt", None),
                                    dwt_b=getattr(vb, "dwt", None),
                                    flag_a=getattr(va, "flag", None),
                                    flag_b=getattr(vb, "flag", None),
                                ):
                                    continue  # Same hull across AIS & surrogate feeds

                                if va.last_seen and vb.last_seen:
                                    if abs((va.last_seen - vb.last_seen).total_seconds()) > settings.STS_MAX_POSITION_AGE_S:
                                        continue  # Positions too far apart in time

                                dist_km = haversine_km(
                                    va.last_lat, va.last_lon,
                                    vb.last_lat, vb.last_lon,
                                )
                                dist_m = dist_km * 1000

                                if is_sts_proximity(dist_m):
                                    pair_key = frozenset({va.mmsi, vb.mmsi})
                                    if pair_key in found_pairs:
                                        continue
                                    
                                    found_pairs.add(pair_key)

                                    mid_lat = (va.last_lat + vb.last_lat) / 2
                                    mid_lon = (va.last_lon + vb.last_lon) / 2

                                    # Exclude encounters inside berth/anchorage polygons or near any global port
                                    near_port, min_port_dist = is_in_or_near_port(
                                        mid_lat,
                                        mid_lon,
                                        oil_ports=oil_ports,
                                        port_zones=port_zones,
                                    )
                                    if near_port:
                                        continue  # Inside/near port, skip

                                    if pair_key not in _active_encounters:
                                        # New potential STS event
                                        _active_encounters[pair_key] = {
                                            "vessel_a_mmsi": min(va.mmsi, vb.mmsi),
                                            "vessel_b_mmsi": max(va.mmsi, vb.mmsi),
                                            "start_time": datetime.now(timezone.utc),
                                            "lat": mid_lat,
                                            "lon": mid_lon,
                                            "distance_from_port_km": min_port_dist,
                                            "va_initial_draft": va.draft,
                                            "vb_initial_draft": vb.draft,
                                        }
                                        stats["encounters"] += 1
                                        logger.debug(
                                            f"STS encounter detected: {va.name} + {vb.name}, "
                                            f"{dist_m:.0f}m apart, {min_port_dist:.0f}km from port"
                                        )

            # Check for encounters that ended (vessels separated)
            ended_pairs = set(_active_encounters.keys()) - found_pairs

            for pair_key in ended_pairs:
                encounter = _active_encounters.pop(pair_key)
                duration = (datetime.now(timezone.utc) - encounter["start_time"]).total_seconds() / 60

                if duration < settings.STS_MIN_DURATION_MIN:
                    continue  # Too brief

                # Calculate confidence
                confidence = 0.0
                if encounter["distance_from_port_km"] > 20:
                    confidence += 0.3
                if duration > 120:  # > 2 hours
                    confidence += 0.2

                # Check draft changes (need to get current vessel data)
                mmsi_a = encounter["vessel_a_mmsi"]
                mmsi_b = encounter["vessel_b_mmsi"]

                va_result = await session.execute(select(Vessel).where(Vessel.mmsi == mmsi_a))
                vb_result = await session.execute(select(Vessel).where(Vessel.mmsi == mmsi_b))
                va = va_result.scalar_one_or_none()
                vb = vb_result.scalar_one_or_none()

                va_draft_change = None
                vb_draft_change = None

                if va and encounter.get("va_initial_draft") and va.draft:
                    va_draft_change = va.draft - encounter["va_initial_draft"]
                if vb and encounter.get("vb_initial_draft") and vb.draft:
                    vb_draft_change = vb.draft - encounter["vb_initial_draft"]

                # Inverse correlation = one loaded, one unloaded
                if va_draft_change and vb_draft_change:
                    if (va_draft_change > 0 and vb_draft_change < 0) or \
                       (va_draft_change < 0 and vb_draft_change > 0):
                        confidence += 0.3

                # Check if either vessel has dark fleet history
                for mmsi in [mmsi_a, mmsi_b]:
                    gap_q = select(AISGap).where(AISGap.mmsi == mmsi).limit(1)
                    gap_result = await session.execute(gap_q)
                    if gap_result.scalar_one_or_none():
                        confidence += 0.2
                        break

                confidence = min(confidence, 1.0)

                if confidence > 0.6:
                    stats["confirmed"] += 1

                # Merge with any recent STS event for the same pair (within 6h) to avoid duplicates
                now_utc = datetime.now(timezone.utc)
                dedup_cutoff = encounter["start_time"] - timedelta(hours=6)
                existing_q = (
                    select(STSEvent)
                    .where(
                        and_(
                            or_(
                                and_(STSEvent.vessel_a_mmsi == mmsi_a, STSEvent.vessel_b_mmsi == mmsi_b),
                                and_(STSEvent.vessel_a_mmsi == mmsi_b, STSEvent.vessel_b_mmsi == mmsi_a),
                            ),
                            or_(
                                STSEvent.end_time >= dedup_cutoff,
                                STSEvent.start_time >= dedup_cutoff,
                            ),
                        )
                    )
                    .order_by(STSEvent.start_time.desc())
                    .limit(1)
                )
                existing_sts = (await session.execute(existing_q)).scalar_one_or_none()

                if existing_sts:
                    total_duration = (now_utc - existing_sts.start_time).total_seconds() / 60
                    if duration <= 120 < total_duration:
                        confidence = min(confidence + 0.2, 1.0)
                    existing_sts.end_time = now_utc
                    existing_sts.confidence = round(max(existing_sts.confidence or 0.0, confidence), 2)
                    if confidence > 0.6 and existing_sts.status != "dismissed":
                        existing_sts.status = "confirmed"
                    if va_draft_change is not None:
                        existing_sts.vessel_a_draft_change = va_draft_change
                    if vb_draft_change is not None:
                        existing_sts.vessel_b_draft_change = vb_draft_change
                else:
                    sts_event = STSEvent(
                        vessel_a_mmsi=mmsi_a,
                        vessel_b_mmsi=mmsi_b,
                        start_time=encounter["start_time"],
                        end_time=now_utc,
                        lat=encounter["lat"],
                        lon=encounter["lon"],
                        distance_from_port_km=encounter["distance_from_port_km"],
                        vessel_a_draft_change=va_draft_change,
                        vessel_b_draft_change=vb_draft_change,
                        status="confirmed" if confidence > 0.6 else "detected",
                        confidence=round(confidence, 2),
                    )
                    session.add(sts_event)

                logger.debug(
                    f"STS EVENT: vessels {mmsi_a} + {mmsi_b}, "
                    f"duration={duration:.0f}min, confidence={confidence:.2f}"
                )

            await session.commit()

        duration = time.time() - start_time
        if any(stats.values()):
            logger.info(f"STS scan complete in {duration:.1f}s — Active Close Encounters: {len(_active_encounters)}. New Encounters: {stats['encounters']}, New Confirmed STS: {stats['confirmed']}")
        else:
             logger.info(f"STS scan complete in {duration:.1f}s — No new events. Active Encounters: {len(_active_encounters)}")
