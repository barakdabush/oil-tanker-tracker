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
from types import SimpleNamespace
from typing import Optional

from sqlalchemy import delete, select, and_, or_, func

from app.config import settings
from app.database import async_session
from app.models import Vessel, VesselPosition, STSEvent, Port, AISGap
from app.services.hormuz_now_ingestion import is_self_sts_pair
from app.services.sanctions import is_surely_sanctioned
from app.services.sts_evidence import (
    assess_event,
    headings_between,
    latest_headings,
    refresh_evidence,
)
from app.services.sts_open_meetings import DETECTOR_INTERVAL, record_open_meetings
from app.types.sts import HullFix
from app.utils.geo import haversine_km
from app.utils.sts_geometry import (
    distance_m,
    heading_swing_deg,
    is_alongside,
    max_alongside_distance_m,
)
from app.utils.mmsi_mid import is_mmsi_flag_compatible
from app.utils.port_zones import (
    ParsedZone,
    commercial_tanker_filter,
    parse_geojson_zone,
    point_in_zone,
)
from app.utils.sts_spoofing import (
    SpoofingSinkDetection,
    compute_bbox_deltas,
    detect_spoofing_sink_vessels,
    find_active_sink_orphan_event_ids,
    find_spoofing_sink_sts_event_ids,
    lon_bbox_ranges,
    verify_sts_event_tracks,
)

logger = logging.getLogger(__name__)
_DELETE_CHUNK_SIZE = 1000


async def _delete_sts_events_chunked(session, event_ids: list) -> None:
    """Delete STSEvent rows in bounded batches to stay well below bind-parameter limits."""
    for start in range(0, len(event_ids), _DELETE_CHUNK_SIZE):
        chunk = event_ids[start : start + _DELETE_CHUNK_SIZE]
        await session.execute(
            delete(STSEvent)
            .where(STSEvent.id.in_(chunk))
            .execution_options(synchronize_session=False)
        )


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


def _hull(vessel, heading: Optional[float] = None) -> HullFix:
    return HullFix(vessel.last_lat, vessel.last_lon, heading, vessel.length, vessel.beam)


def _large_pair(va, vb) -> bool:
    return all((getattr(v, "dwt", None) or 0) >= settings.STS_ANCHORAGE_MIN_DWT for v in (va, vb))


def match_encounter(va, vb, *, near_port: bool, headings: dict[int, float], active_rule: Optional[str]) -> Optional[str]:
    """The rule under which two slow tankers count as an encounter right now, or None.

    ``contact``: antennas almost touching, offshore (the original rule).
    ``alongside``: offshore, parallel and side by side for their size.
    ``anchorage``: inside a port area, large tankers only, parallel and side by side.
    An open encounter that is alongside, in an anchorage or between two large tankers
    survives a heading mismatch, because stored headings lag while the pair swings.
    """
    a, b = _hull(va, headings.get(va.mmsi)), _hull(vb, headings.get(vb.mmsi))
    dist_m = distance_m(a, b)
    if not near_port and is_sts_proximity(dist_m):
        return "contact"
    if near_port and not _large_pair(va, vb):
        return None
    held = active_rule in ("alongside", "anchorage") or (active_rule == "contact" and _large_pair(va, vb))
    if held and dist_m <= max_alongside_distance_m(a, b):
        return active_rule
    if is_alongside(a, b):
        return "anchorage" if near_port else "alongside"
    return None


def merged_rule(previous: Optional[str], current: str, is_new: bool) -> str:
    """A pair that ever met the original contact rule stays in the comparable series."""
    if current == "contact" or (not is_new and previous in (None, "contact")):
        return "contact"
    return current


def pairs_that_ended(found_pairs: set, now: datetime) -> set:
    """Open encounters that are over. Held ones get a grace period for swing and missed reports."""
    grace = timedelta(minutes=settings.STS_ENCOUNTER_GRACE_MIN)
    return {
        key
        for key, encounter in _active_encounters.items()
        if key not in found_pairs
        and not (encounter.get("held") and now - encounter["last_together"] <= grace)
    }


def track_contact(encounter: dict, touching: bool, now: datetime) -> None:
    """Remember whether the original rule (touching for the minimum duration) was ever met."""
    if not touching:
        encounter["contact_since"] = None
        return
    encounter["contact_since"] = encounter.get("contact_since") or now
    if now - encounter["contact_since"] >= timedelta(minutes=settings.STS_MIN_DURATION_MIN):
        encounter["comparable"] = True


def stored_rule(encounter: dict) -> str:
    """``contact`` only when the original rule was met, so the forecast series keeps its meaning."""
    rule = encounter.get("rule", "contact")
    if encounter.get("comparable", rule == "contact"):
        return "contact"
    return "alongside" if rule == "contact" else rule


async def _is_floating(session, encounter: dict, end: datetime) -> bool:
    """True when either tanker swung enough to rule out two neighbouring jetty berths."""
    for mmsi in (encounter["vessel_a_mmsi"], encounter["vessel_b_mmsi"]):
        headings = await headings_between(session, mmsi, encounter["start_time"], end)
        swing = heading_swing_deg(headings)
        if swing is not None and swing > settings.STS_MIN_SWING_DEG:
            return True
    return False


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
            await asyncio.sleep(DETECTOR_INTERVAL.total_seconds())

    async def _record_encounters(self, session, candidate_pairs, *, oil_ports, port_zones, stats) -> set:
        """Open or refresh the encounters among nearby pairs; return the keys still together."""
        now = datetime.now(timezone.utc)
        judged, heading_mmsis = [], set()
        for va, vb in candidate_pairs:
            mid_lat = (va.last_lat + vb.last_lat) / 2
            mid_lon = (va.last_lon + vb.last_lon) / 2
            near_port, port_km = is_in_or_near_port(mid_lat, mid_lon, oil_ports=oil_ports, port_zones=port_zones)
            needs_heading = (
                _large_pair(va, vb) if near_port else not is_sts_proximity(distance_m(_hull(va), _hull(vb)))
            )
            if needs_heading:
                heading_mmsis.update((va.mmsi, vb.mmsi))
            judged.append((va, vb, mid_lat, mid_lon, near_port, port_km))
        headings = await latest_headings(session, sorted(heading_mmsis), now)

        together = set()
        for va, vb, mid_lat, mid_lon, near_port, port_km in judged:
            pair_key = frozenset({va.mmsi, vb.mmsi})
            active = _active_encounters.get(pair_key)
            rule = match_encounter(
                va, vb, near_port=near_port, headings=headings,
                active_rule=active.get("rule") if active else None,
            )
            if rule is None:
                continue
            together.add(pair_key)
            touching = not near_port and is_sts_proximity(distance_m(_hull(va), _hull(vb)))
            if active:
                if rule == "contact":
                    active["rule"] = rule
                active["last_together"] = now
                track_contact(active, touching, now)
                continue
            _active_encounters[pair_key] = {
                "vessel_a_mmsi": min(va.mmsi, vb.mmsi),
                "vessel_b_mmsi": max(va.mmsi, vb.mmsi),
                "start_time": now,
                "lat": mid_lat,
                "lon": mid_lon,
                "distance_from_port_km": port_km,
                "va_initial_draft": va.draft,
                "vb_initial_draft": vb.draft,
                "rule": rule,
                "held": rule != "contact" or _large_pair(va, vb),
                "last_together": now,
                "comparable": False,
                "contact_since": now if touching else None,
            }
            stats["encounters"] += 1
            logger.debug(f"STS {rule}: {va.name} + {vb.name}, {port_km:.0f}km from port")
        return together

    async def detect(self):
        """Find tanker pairs in close proximity far from ports."""
        start_time = time.time()
        stats = {"encounters": 0, "confirmed": 0, "spoofing_sinks": 0, "spoof_suppressed": 0}
        open_before = set(_active_encounters)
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

            # Exclude offshore vessels stacked inside an active GNSS spoofing sink (>=3 distinct hulls within 100 m).
            # Filter out in-port clusters (e.g., berthed tankers at terminals) so busy oil ports never trigger
            # false spoofing alerts or unnecessary DB lookups.
            now_scan = datetime.now(timezone.utc)
            vessels_by_mmsi = {v.mmsi: v for v in vessels}
            raw_sink_detection = detect_spoofing_sink_vessels(
                slow_vessels,
                radius_m=settings.STS_SPOOFING_SINK_RADIUS_M,
                max_time_delta_s=settings.STS_MAX_POSITION_AGE_S,
                min_vessels=settings.STS_SPOOFING_SINK_MIN_VESSELS,
            )
            offshore_clusters = tuple(
                cluster
                for cluster in raw_sink_detection.clusters
                if not is_in_or_near_port(
                    cluster.center_lat,
                    cluster.center_lon,
                    oil_ports=oil_ports,
                    port_zones=port_zones,
                )[0]
            )
            sink_detection = SpoofingSinkDetection(
                sink_mmsis=frozenset(mmsi for cluster in offshore_clusters for mmsi in cluster.mmsis),
                clusters=offshore_clusters,
            )
            if sink_detection.clusters:
                stats["spoofing_sinks"] = len(sink_detection.clusters)
                logger.info(
                    "GNSS spoofing sink detected: %d offshore cluster(s) covering %d vessel(s) excluded from STS pairing",
                    len(sink_detection.clusters),
                    len(sink_detection.sink_mmsis),
                )
                # Abort ONLY in-flight encounters located inside an active sink (<=100 m) or
                # involving a sink vessel within 200 m of the sink centroid, so distant genuine STS
                # transfers and unrelated encounters 101–200 m away are never disturbed.
                for active_key, active_enc in list(_active_encounters.items()):
                    enc_lat = active_enc.get("lat")
                    enc_lon = active_enc.get("lon")
                    involves_sink_vessel = (
                        active_enc["vessel_a_mmsi"] in sink_detection.sink_mmsis
                        or active_enc["vessel_b_mmsi"] in sink_detection.sink_mmsis
                    )
                    inside_sink_core = sink_detection.is_point_in_sink(
                        enc_lat, enc_lon, settings.STS_SPOOFING_SINK_RADIUS_M
                    )
                    sink_vessel_near_sink = involves_sink_vessel and (
                        enc_lat is None
                        or enc_lon is None
                        or sink_detection.is_point_in_sink(
                            enc_lat, enc_lon, settings.STS_SPOOFING_SINK_RADIUS_M * 2.0
                        )
                    )
                    if inside_sink_core or sink_vessel_near_sink:
                        _active_encounters.pop(active_key, None)
                        stats["spoof_suppressed"] += 1

                # Purge earlier orphaned 2-ship STSEvent rows concurrently overlapping an active sink's
                # actual vessel timestamp window (strictly Criterion 1 overlap).
                overlap_pad_delta = timedelta(seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S)
                sink_db_filters = []
                for cluster in sink_detection.clusters:
                    lat_d, lon_d = compute_bbox_deltas(cluster.center_lat, settings.STS_SPOOFING_SINK_RADIUS_M)
                    lon_clause = or_(
                        *(STSEvent.lon.between(lo, hi) for lo, hi in lon_bbox_ranges(cluster.center_lon, lon_d))
                    )
                    c_min = cluster.min_seen or now_scan
                    c_max = cluster.max_seen or c_min
                    sink_db_filters.append(
                        and_(
                            STSEvent.lat.between(cluster.center_lat - lat_d, cluster.center_lat + lat_d),
                            lon_clause,
                            STSEvent.start_time <= c_max + overlap_pad_delta,
                            or_(
                                STSEvent.end_time >= c_min - overlap_pad_delta,
                                and_(
                                    STSEvent.end_time.is_(None),
                                    STSEvent.start_time >= c_min - overlap_pad_delta,
                                ),
                            ),
                        )
                    )
                if sink_db_filters:
                    candidate_orphans = list(
                        (await session.execute(select(STSEvent).where(or_(*sink_db_filters)))).scalars().all()
                    )
                    orphan_ids_to_delete = find_active_sink_orphan_event_ids(
                        candidate_orphans,
                        sink_detection,
                        now_scan,
                        concurrent_radius_m=settings.STS_SPOOFING_SINK_RADIUS_M,
                        overlap_pad_seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S,
                    )
                    if orphan_ids_to_delete:
                        await _delete_sts_events_chunked(session, orphan_ids_to_delete)
                        stats["spoof_suppressed"] += len(orphan_ids_to_delete)
                        logger.info(
                            "Active GNSS spoofing sink purged %d earlier orphaned STSEvent row(s)",
                            len(orphan_ids_to_delete),
                        )

            pairable_vessels = (
                [v for v in slow_vessels if v.mmsi not in sink_detection.sink_mmsis]
                if sink_detection.sink_mmsis
                else slow_vessels
            )

            found_pairs = set()
            candidate_pairs: list[tuple] = []

            # --- O(N) Spatial Grid Optimization ---
            # Group vessels into ~1.1km integer buckets (1/100th of a degree)
            # This turns a ~80M connection check into fewer than ~2000!
            grid = {}
            for v in pairable_vessels:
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

                                hull_a, hull_b = _hull(va), _hull(vb)
                                reach_m = max(settings.STS_PROXIMITY_M, max_alongside_distance_m(hull_a, hull_b))
                                if distance_m(hull_a, hull_b) <= reach_m:
                                    pair_key = frozenset({va.mmsi, vb.mmsi})
                                    if pair_key not in found_pairs:
                                        found_pairs.add(pair_key)
                                        candidate_pairs.append((va, vb))

            found_pairs = await self._record_encounters(
                session, candidate_pairs, oil_ports=oil_ports, port_zones=port_zones, stats=stats
            )

            # Check for encounters that ended (vessels separated)
            now_utc = datetime.now(timezone.utc)
            ended_pairs = pairs_that_ended(found_pairs, now_utc)
            ended_candidates: list[tuple[object, dict, float]] = []

            for pair_key in ended_pairs:
                encounter = _active_encounters.pop(pair_key)
                encounter["end_time"] = encounter["last_together"] if encounter.get("held") else now_utc
                duration = (encounter["end_time"] - encounter["start_time"]).total_seconds() / 60

                if duration < settings.STS_MIN_DURATION_MIN:
                    continue  # Too brief

                ended_candidates.append((object(), encounter, duration))

            # Guard against staggered/rolling GNSS spoofing sinks (e.g., vessels snapping onto
            # the same ~20 m spot across consecutive 10-minute scans) before persisting.
            if ended_candidates:
                window_delta = timedelta(hours=settings.STS_SPOOFING_SINK_WINDOW_HOURS)
                overlap_pad_delta = timedelta(seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S)
                max_sink_radius_m = max(
                    settings.STS_SPOOFING_SINK_RADIUS_M,
                    settings.STS_SPOOFING_SINK_TIGHT_RADIUS_M,
                )
                nearby_filters = []
                for _, enc, _ in ended_candidates:
                    enc_lat = enc.get("lat")
                    enc_lon = enc.get("lon")
                    if enc_lat is None or enc_lon is None:
                        continue
                    lat_d, lon_d = compute_bbox_deltas(enc_lat, max_sink_radius_m)
                    lon_clause = or_(
                        *(STSEvent.lon.between(lo, hi) for lo, hi in lon_bbox_ranges(enc_lon, lon_d))
                    )
                    nearby_filters.append(
                        and_(
                            STSEvent.lat.between(enc_lat - lat_d, enc_lat + lat_d),
                            lon_clause,
                            or_(
                                STSEvent.start_time >= enc["start_time"] - window_delta,
                                STSEvent.end_time >= enc["start_time"] - overlap_pad_delta,
                            ),
                            STSEvent.start_time <= now_utc + window_delta,
                        )
                    )
                nearby_db_events = (
                    list(
                        (
                            await session.execute(
                                select(STSEvent).where(
                                    STSEvent.status != "dismissed",
                                    or_(*nearby_filters),
                                )
                            )
                        ).scalars().all()
                    )
                    if nearby_filters
                    else []
                )
                candidate_stubs = [
                    SimpleNamespace(
                        id=sentinel_id,
                        vessel_a_mmsi=enc["vessel_a_mmsi"],
                        vessel_b_mmsi=enc["vessel_b_mmsi"],
                        lat=enc["lat"],
                        lon=enc["lon"],
                        start_time=enc["start_time"],
                        end_time=now_utc,
                    )
                    for sentinel_id, enc, _ in ended_candidates
                ]
                combined_events = [*candidate_stubs, *nearby_db_events]
                if len(combined_events) >= 2:
                    # Enrich any MMSIs not already in the current scan snapshot so same-hull
                    # duplicate MMSIs (real + synthetic) collapse to 1 physical tanker.
                    needed_mmsis = {
                        int(m)
                        for evt in combined_events
                        for m in (evt.vessel_a_mmsi, evt.vessel_b_mmsi)
                        if int(m) not in vessels_by_mmsi
                    }
                    if needed_mmsis:
                        extra_vessels = (
                            await session.execute(select(Vessel).where(Vessel.mmsi.in_(needed_mmsis)))
                        ).scalars().all()
                        for v in extra_vessels:
                            vessels_by_mmsi[v.mmsi] = v

                    flagged_ids = find_spoofing_sink_sts_event_ids(
                        combined_events,
                        vessels_by_mmsi=vessels_by_mmsi,
                        concurrent_radius_m=settings.STS_SPOOFING_SINK_RADIUS_M,
                        tight_radius_m=settings.STS_SPOOFING_SINK_TIGHT_RADIUS_M,
                        overlap_pad_seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S,
                        window_hours=settings.STS_SPOOFING_SINK_WINDOW_HOURS,
                        min_concurrent_vessels=settings.STS_SPOOFING_SINK_MIN_VESSELS,
                        min_window_vessels=settings.STS_SPOOFING_SINK_WINDOW_MIN_VESSELS,
                    )
                else:
                    flagged_ids = set()

                if flagged_ids:
                    sentinel_set = {sentinel_id for sentinel_id, _, _ in ended_candidates}
                    stale_db_ids = [evt_id for evt_id in flagged_ids if evt_id not in sentinel_set]
                    suppressed_candidates = [
                        item for item in ended_candidates if item[0] in flagged_ids
                    ]
                    stats["spoof_suppressed"] += len(suppressed_candidates) + len(stale_db_ids)
                    ended_candidates = [
                        item for item in ended_candidates if item[0] not in flagged_ids
                    ]
                    if stale_db_ids:
                        await _delete_sts_events_chunked(session, stale_db_ids)
                    logger.info(
                        "Rolling GNSS spoofing sink suppressed: %d candidate(s) discarded, %d earlier sibling row(s) removed",
                        len(suppressed_candidates),
                        len(stale_db_ids),
                    )

            # Verify each surviving candidate against both vessels' despiked VesselPosition tracks
            # to reject 2-ship GNSS teleport-ghost encounters (e.g., anchored tankers briefly
            # snapped 50 km offshore onto a spoofed coordinate) before persisting.
            if ended_candidates:
                context_delta = timedelta(hours=settings.STS_TRACK_VERIFY_CONTEXT_HOURS)
                cand_mmsis = sorted(
                    {
                        m
                        for _, enc, _ in ended_candidates
                        for m in (enc["vessel_a_mmsi"], enc["vessel_b_mmsi"])
                    }
                )
                min_cand_start = min(enc["start_time"] for _, enc, _ in ended_candidates)
                pos_rows = (
                    await session.execute(
                        select(
                            VesselPosition.mmsi,
                            VesselPosition.time,
                            VesselPosition.latitude,
                            VesselPosition.longitude,
                            VesselPosition.speed,
                        )
                        .where(
                            VesselPosition.mmsi.in_(cand_mmsis),
                            VesselPosition.time >= min_cand_start - context_delta,
                            VesselPosition.time <= now_utc + context_delta,
                        )
                        .order_by(VesselPosition.time.asc())
                    )
                ).all()
                pos_by_mmsi: dict[int, list] = {}
                for row in pos_rows:
                    pos_by_mmsi.setdefault(int(row.mmsi), []).append(row)

                verified_candidates: list[tuple[object, dict, float]] = []
                for sentinel_id, encounter, duration in ended_candidates:
                    if encounter.get("rule") == "anchorage" and not await _is_floating(session, encounter, encounter["end_time"]):
                        continue
                    stub = SimpleNamespace(
                        lat=encounter["lat"],
                        lon=encounter["lon"],
                        start_time=encounter["start_time"],
                        end_time=now_utc,
                    )
                    is_valid, reason = verify_sts_event_tracks(
                        stub,
                        pos_by_mmsi.get(encounter["vessel_a_mmsi"], ()),
                        pos_by_mmsi.get(encounter["vessel_b_mmsi"], ()),
                        verify_radius_m=settings.STS_TRACK_VERIFY_RADIUS_M,
                        context_hours=settings.STS_TRACK_VERIFY_CONTEXT_HOURS,
                    )
                    if not is_valid:
                        stats["spoof_suppressed"] += 1
                        logger.info(
                            "GNSS teleport-ghost STS discarded before persist: %s + %s (%s)",
                            encounter["vessel_a_mmsi"],
                            encounter["vessel_b_mmsi"],
                            reason,
                        )
                        continue
                    verified_candidates.append((sentinel_id, encounter, duration))
                ended_candidates = verified_candidates

            for _, encounter, duration in ended_candidates:
                # Calculate confidence
                confidence = 0.0
                if encounter["distance_from_port_km"] > 20:
                    confidence += 0.3
                if duration > 120:  # > 2 hours
                    confidence += 0.2

                mmsi_a = encounter["vessel_a_mmsi"]
                mmsi_b = encounter["vessel_b_mmsi"]
                va = (await session.execute(select(Vessel).where(Vessel.mmsi == mmsi_a))).scalar_one_or_none()
                vb = (await session.execute(select(Vessel).where(Vessel.mmsi == mmsi_b))).scalar_one_or_none()

                va_draft_change = None
                vb_draft_change = None

                if va and encounter.get("va_initial_draft") and va.draft:
                    va_draft_change = va.draft - encounter["va_initial_draft"]
                if vb and encounter.get("vb_initial_draft") and vb.draft:
                    vb_draft_change = vb.draft - encounter["vb_initial_draft"]

                # Inverse correlation = one loaded, one unloaded
                opposite_drafts = bool(
                    va_draft_change and vb_draft_change and va_draft_change * vb_draft_change < 0
                )
                if opposite_drafts:
                    confidence += settings.STS_DRAFT_CONFIDENCE

                # Check if either vessel has dark fleet history
                for mmsi in [mmsi_a, mmsi_b]:
                    gap_q = select(AISGap).where(AISGap.mmsi == mmsi).limit(1)
                    gap_result = await session.execute(gap_q)
                    if gap_result.scalar_one_or_none():
                        confidence += 0.2
                        break

                # Merge with any recent STS event for the same pair (within 6h) to avoid duplicates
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

                sts_event = existing_sts or STSEvent(
                    vessel_a_mmsi=mmsi_a,
                    vessel_b_mmsi=mmsi_b,
                    start_time=encounter["start_time"],
                    lat=encounter["lat"],
                    lon=encounter["lon"],
                    distance_from_port_km=encounter["distance_from_port_km"],
                    status="detected",
                )
                if existing_sts and duration <= 120 < (now_utc - existing_sts.start_time).total_seconds() / 60:
                    confidence += 0.2
                sts_event.end_time = encounter["end_time"]
                sts_event.detection_rule = merged_rule(
                    sts_event.detection_rule, stored_rule(encounter), existing_sts is None
                )

                if va_draft_change is not None:
                    sts_event.vessel_a_draft_change = va_draft_change
                if vb_draft_change is not None:
                    sts_event.vessel_b_draft_change = vb_draft_change

                sanctioned = False
                if va and vb:
                    await assess_event(session, sts_event, va, vb)
                    sanctioned = await is_surely_sanctioned(session, (va, vb))
                    if sts_event.cargo_transfer == "confirmed" and not opposite_drafts:
                        confidence += settings.STS_DRAFT_CONFIDENCE

                # A sanction raises confidence but never confirms a transfer on its own.
                confirmed = confidence > 0.6
                if sanctioned:
                    confidence += settings.STS_SANCTION_CONFIDENCE
                sts_event.sanctioned_vessel = sanctioned
                sts_event.confidence = round(max(sts_event.confidence or 0.0, min(confidence, 1.0)), 2)
                if confirmed and sts_event.status != "dismissed":
                    sts_event.status = "confirmed"
                    stats["confirmed"] += 1
                if existing_sts is None:
                    session.add(sts_event)

                logger.debug(
                    f"STS EVENT: vessels {mmsi_a} + {mmsi_b}, "
                    f"duration={duration:.0f}min, confidence={confidence:.2f}"
                )

            stats["confirmed"] += await refresh_evidence(session)
            await session.commit()

        await record_open_meetings(async_session, _active_encounters, found_pairs, open_before, now_utc)

        duration = time.time() - start_time
        if any(stats.values()):
            logger.info(
                f"STS scan complete in {duration:.1f}s — Active Close Encounters: {len(_active_encounters)}. "
                f"New Encounters: {stats['encounters']}, New Confirmed STS: {stats['confirmed']}, "
                f"Spoofing Sinks: {stats['spoofing_sinks']}, Suppressed: {stats['spoof_suppressed']}"
            )
        else:
            logger.info(f"STS scan complete in {duration:.1f}s — No new events. Active Encounters: {len(_active_encounters)}")
