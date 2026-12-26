"""Chokepoint monitoring engine.

Tracks tanker transits through critical maritime chokepoints (Hormuz, Suez,
Malacca, etc.) using a hybrid detection algorithm:
  1. Live polygon containment (entry/exit tracking for vessels broadcasting AIS
     inside the chokepoint boundary polygon).
  2. Gate-line & polygon-segment crossing detection across consecutive vessel
     position pairs (catches vessels that turn off AIS / go dark before a
     strait and reappear on the other side, or jump across narrow straits
     between sparse AIS pings).
"""

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from shapely import wkt as shapely_wkt
from shapely.geometry import LineString, Point, Polygon
from shapely.prepared import prep
from sqlalchemy import and_, select, text

from app.config import settings
from app.database import async_session
from app.models import ChokepointTransit, Vessel
from app.services.vessel_state_classifier import determine_cargo_status
from app.utils.cargo import estimate_cargo_on_board
from app.utils.geo import (
    bearing_to_direction,
    haversine_km,
    initial_bearing_deg,
    segment_crosses_linestring,
    segment_intersects_polygon,
)

logger = logging.getLogger(__name__)


def _resolve_transit_cargo(
    *,
    draft_on_entry: Optional[float],
    vessel: Any,
) -> tuple[str, Optional[float]]:
    """Snapshot `(cargo_status, estimated_barrels)` at chokepoint entry time."""
    length_m = getattr(vessel, "length", None)
    beam_m = getattr(vessel, "beam", None)
    min_draft = getattr(vessel, "min_draft", None)
    max_draft = getattr(vessel, "max_draft", None)
    dwt = getattr(vessel, "dwt", None)

    status = determine_cargo_status(
        draft=draft_on_entry if draft_on_entry is not None else getattr(vessel, "draft", None),
        min_draft=min_draft,
        max_draft=max_draft,
        latest_cargo_event_type=None,
        length_m=length_m,
    )
    if status == "unknown":
        fallback = getattr(vessel, "cargo_status", None)
        if fallback in ("laden", "ballast"):
            status = fallback

    if status == "laden":
        estimate = estimate_cargo_on_board(
            draft_on_entry if draft_on_entry is not None else getattr(vessel, "draft", None),
            own_empty_draft=getattr(vessel, "own_empty_draft", None),
            own_full_draft=getattr(vessel, "own_full_draft", None),
            length_m=length_m,
            beam_m=beam_m,
            dwt=dwt,
            assume_laden=True,
        )
        return status, estimate.barrels if estimate else None
    if status == "ballast":
        return status, 0.0
    return "unknown", None


# Maximum plausible single chokepoint transit duration (72 hours). Longer entry->exit
# spans reflect AIS blackouts or vessels leaving/returning weeks later, not a real transit.
MAX_PLAUSIBLE_TRANSIT_DURATION_MIN = 4320.0
ACTIVE_TRANSIT_MAX_HOURS = MAX_PLAUSIBLE_TRANSIT_DURATION_MIN / 60.0  # 72h
ACTIVE_TRANSIT_SILENCE_HOURS = 6.0

# Fallback gate lines (lon, lat) in case a chokepoint row has gate_line IS NULL.
# Each transect crosses the strait throat and extends inland across adjacent land
# barriers so straight-line chords between pre-gap and post-gap positions
# reliably intersect the gate even around coastal bends (e.g. Musandam Peninsula).
DEFAULT_GATE_LINES_WKT: dict[str, str] = {
    "Strait of Hormuz": "LINESTRING(56.50 28.50, 56.35 26.40, 55.50 21.50)",
    "Strait of Malacca": "LINESTRING(101.00 0.50, 102.80 3.00)",
    "Suez Canal": "LINESTRING(29.00 30.55, 36.00 30.55)",
    "Bab el-Mandeb": "LINESTRING(40.00 10.50, 43.30 12.65, 46.50 15.00)",
    "Turkish Straits (Bosporus)": "LINESTRING(28.40 41.12, 29.80 41.12)",
    "Danish Straits": "LINESTRING(9.80 55.40, 13.50 55.80)",
    "Cape of Good Hope": "LINESTRING(18.50 -33.80, 18.50 -37.50)",
    "Panama Canal": "LINESTRING(-80.30 8.90, -79.20 9.35)",
}

# Closed-basin definitions for chokepoints that are the sole maritime exit of an
# enclosed sea. If a vessel's consecutive positions have one point inside the
# basin and one outside (regardless of distance), it MUST have transited the
# chokepoint.
CLOSED_BASIN_CONFIG: dict[str, dict] = {
    "Strait of Hormuz": {
        "polygon": Polygon([
            (47.50, 30.60),
            (50.50, 30.60),
            (56.45, 27.35),
            (56.35, 26.40),
            (56.05, 25.70),
            (55.75, 24.50),
            (51.50, 23.50),
            (47.50, 27.50),
            (47.50, 30.60),
        ]),
        "center": (26.40, 56.35),  # (lat, lon) of strait throat
        "outbound_direction": "eastbound",
        "inbound_direction": "westbound",
    },
    "Turkish Straits (Bosporus)": {
        "polygon": Polygon([
            (27.00, 41.15),
            (42.50, 41.15),
            (42.50, 47.50),
            (27.00, 47.50),
            (27.00, 41.15),
        ]),
        "center": (41.12, 29.05),
        "outbound_direction": "southbound",
        "inbound_direction": "northbound",
    },
}

# Track which vessels are currently inside each chokepoint
# Key: (mmsi, chokepoint_id), Value: transit_start_time
_vessels_in_chokepoint: dict[tuple[int, int], datetime] = {}


def _point_in_bounds(
    lon: float, lat: float, bounds: Optional[tuple[float, float, float, float]]
) -> bool:
    if bounds is None:
        return False
    return bounds[0] <= lon <= bounds[2] and bounds[1] <= lat <= bounds[3]


def _segment_overlaps_bounds(
    p1_lon: float,
    p1_lat: float,
    p2_lon: float,
    p2_lat: float,
    bounds: Optional[tuple[float, float, float, float]],
) -> bool:
    if bounds is None:
        return False
    minx, miny, maxx, maxy = bounds
    if (p1_lon < minx and p2_lon < minx) or (p1_lon > maxx and p2_lon > maxx):
        return False
    if (p1_lat < miny and p2_lat < miny) or (p1_lat > maxy and p2_lat > maxy):
        return False
    return True


@dataclass(frozen=True)
class ChokepointGeometry:
    """In-memory Shapely geometry representation of a chokepoint."""

    id: int
    name: str
    congestion_threshold: int
    polygon: Optional[Polygon]
    gate_line: Optional[LineString]
    basin_polygon: Optional[Polygon] = None
    basin_center: Optional[tuple[float, float]] = None  # (lat, lon)
    basin_outbound_direction: str = "eastbound"
    basin_inbound_direction: str = "westbound"
    poly_bounds: Optional[tuple[float, float, float, float]] = field(
        init=False, repr=False, compare=False, default=None
    )
    gate_bounds: Optional[tuple[float, float, float, float]] = field(
        init=False, repr=False, compare=False, default=None
    )
    basin_bounds: Optional[tuple[float, float, float, float]] = field(
        init=False, repr=False, compare=False, default=None
    )
    prep_polygon: Any = field(init=False, repr=False, compare=False, default=None)
    prep_basin: Any = field(init=False, repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self.polygon is not None:
            object.__setattr__(self, "poly_bounds", self.polygon.bounds)
            object.__setattr__(self, "prep_polygon", prep(self.polygon))
        if self.gate_line is not None:
            object.__setattr__(self, "gate_bounds", self.gate_line.bounds)
        if self.basin_polygon is not None:
            object.__setattr__(self, "basin_bounds", self.basin_polygon.bounds)
            object.__setattr__(self, "prep_basin", prep(self.basin_polygon))

    def contains_polygon(self, lon: float, lat: float) -> bool:
        b = self.poly_bounds
        if b is None or lon < b[0] or lon > b[2] or lat < b[1] or lat > b[3]:
            return False
        return self.prep_polygon.contains(Point(lon, lat))

    def contains_basin(self, lon: float, lat: float) -> bool:
        b = self.basin_bounds
        if b is None or lon < b[0] or lon > b[2] or lat < b[1] or lat > b[3]:
            return False
        return self.prep_basin.contains(Point(lon, lat))


@dataclass(frozen=True)
class TrackPoint:
    """Single chronological vessel position point."""

    time: datetime
    lat: float
    lon: float
    course: Optional[float] = None
    draft: Optional[float] = None


@dataclass(frozen=True)
class CrossingMatch:
    """Result of a detected segment crossing through a chokepoint."""

    crossing_time: datetime
    direction: str
    method: str  # "gate_crossing" | "polygon_segment" | "basin_transition"
    fraction: float
    p1: TrackPoint
    p2: TrackPoint


@dataclass
class TrackEvaluationResult:
    """Transit events produced by evaluating a vessel track against a chokepoint."""

    new_transits: list[dict]
    closed_transits: list[dict]
    direction_updates: list[dict]


def detect_segment_crossing(
    p1: TrackPoint,
    p2: TrackPoint,
    cp: ChokepointGeometry,
    *,
    max_gap_hours: float = 720.0,
    max_distance_km: float = 2500.0,
    max_implied_speed_knots: float = 35.0,
    rejected_counts: Optional[dict[str, int]] = None,
    p1_in_basin: Optional[bool] = None,
    p2_in_basin: Optional[bool] = None,
    p1_in_poly: Optional[bool] = None,
    p2_in_poly: Optional[bool] = None,
) -> Optional[CrossingMatch]:
    """Determine whether the movement segment (p1 -> p2) crossed chokepoint `cp`.

    Applies temporal, spatial, and physical-speed safeguards to reject GPS
    spoofing / teleport glitches and stale cross-ocean gaps. For enclosed sea
    basins (e.g. Persian Gulf -> Strait of Hormuz), transitioning into or out
    of the basin guarantees a transit regardless of distance between AIS boxes.
    """
    dt_seconds = (p2.time - p1.time).total_seconds()
    if dt_seconds <= 0:
        return None

    # Fast stationary skip: <= 0.0003 deg in both axes is guaranteed < 0.05 km everywhere on Earth
    if abs(p2.lat - p1.lat) < 0.0003 and abs(p2.lon - p1.lon) < 0.0003:
        return None

    # Fast bounding-box pre-filter: skip haversine & Shapely completely when the segment
    # cannot possibly touch the basin, gate line, or boundary polygon.
    can_hit_basin = (
        cp.basin_bounds is not None
        and (
            (p1_in_basin if p1_in_basin is not None else _point_in_bounds(p1.lon, p1.lat, cp.basin_bounds))
            or (p2_in_basin if p2_in_basin is not None else _point_in_bounds(p2.lon, p2.lat, cp.basin_bounds))
        )
    )
    can_hit_gate = _segment_overlaps_bounds(p1.lon, p1.lat, p2.lon, p2.lat, cp.gate_bounds)
    can_hit_poly = _segment_overlaps_bounds(p1.lon, p1.lat, p2.lon, p2.lat, cp.poly_bounds)
    if not can_hit_basin and not can_hit_gate and not can_hit_poly:
        return None

    dt_hours = dt_seconds / 3600.0
    dist_km = haversine_km(p1.lat, p1.lon, p2.lat, p2.lon)
    if dist_km < 0.05:
        return None

    speed_too_high = (
        dt_hours >= 0.05 and ((dist_km / 1.852) / dt_hours) > max_implied_speed_knots
    )

    # Check 0: Closed-basin transition (sole maritime exit, e.g. Persian Gulf <-> Hormuz).
    # Catches tankers going dark in the Gulf and reappearing in Malacca, Red Sea, or Cape
    # without any false positives from cross-continental chords.
    if can_hit_basin:
        in_b1 = p1_in_basin if p1_in_basin is not None else cp.contains_basin(p1.lon, p1.lat)
        in_b2 = p2_in_basin if p2_in_basin is not None else cp.contains_basin(p2.lon, p2.lat)
        if in_b1 != in_b2:
            if speed_too_high:
                if rejected_counts is not None:
                    rejected_counts["speed_too_high"] = rejected_counts.get("speed_too_high", 0) + 1
                return None
            if cp.basin_center is not None:
                c_lat, c_lon = cp.basin_center
                d1 = haversine_km(p1.lat, p1.lon, c_lat, c_lon)
                d2 = haversine_km(c_lat, c_lon, p2.lat, p2.lon)
                frac = d1 / (d1 + d2) if (d1 + d2) > 0 else 0.5
            else:
                frac = 0.5
            frac = max(0.0, min(1.0, float(frac)))
            crossing_time = p1.time + timedelta(seconds=frac * dt_seconds)
            direction = (
                cp.basin_outbound_direction if in_b1 else cp.basin_inbound_direction
            )
            return CrossingMatch(
                crossing_time=crossing_time,
                direction=direction,
                method="basin_transition",
                fraction=frac,
                p1=p1,
                p2=p2,
            )

    if not can_hit_gate and not can_hit_poly:
        return None

    rejection_reason: Optional[str] = None
    if dt_hours > max_gap_hours:
        rejection_reason = "gap_too_long"
    elif dist_km > max_distance_km:
        rejection_reason = "distance_too_far"
    elif speed_too_high:
        rejection_reason = "speed_too_high"

    if rejection_reason is not None:
        if rejected_counts is not None and can_hit_gate and cp.gate_line is not None:
            if segment_crosses_linestring(p1.lon, p1.lat, p2.lon, p2.lat, cp.gate_line) is not None:
                rejected_counts[rejection_reason] = rejected_counts.get(rejection_reason, 0) + 1
        return None

    # Primary check: gate-line crossing (handles dark transits & coastal bends)
    if can_hit_gate and cp.gate_line is not None:
        frac = segment_crosses_linestring(p1.lon, p1.lat, p2.lon, p2.lat, cp.gate_line)
        if frac is not None:
            crossing_time = p1.time + timedelta(seconds=frac * dt_seconds)
            direction = bearing_to_direction(
                initial_bearing_deg(p1.lat, p1.lon, p2.lat, p2.lon)
            )
            return CrossingMatch(
                crossing_time=crossing_time,
                direction=direction,
                method="gate_crossing",
                fraction=frac,
                p1=p1,
                p2=p2,
            )

    # Secondary fallback: segment passes completely across boundary_polygon
    # without either endpoint being inside (e.g. narrow strait / no gate line)
    if can_hit_poly and cp.polygon is not None:
        p1_inside = p1_in_poly if p1_in_poly is not None else cp.contains_polygon(p1.lon, p1.lat)
        p2_inside = p2_in_poly if p2_in_poly is not None else cp.contains_polygon(p2.lon, p2.lat)
        if not p1_inside and not p2_inside:
            frac = segment_intersects_polygon(p1.lon, p1.lat, p2.lon, p2.lat, cp.polygon)
            if frac is not None:
                crossing_time = p1.time + timedelta(seconds=frac * dt_seconds)
                direction = bearing_to_direction(
                    initial_bearing_deg(p1.lat, p1.lon, p2.lat, p2.lon)
                )
                return CrossingMatch(
                    crossing_time=crossing_time,
                    direction=direction,
                    method="polygon_segment",
                    fraction=frac,
                    p1=p1,
                    p2=p2,
                )

    return None


def evaluate_vessel_track(
    *,
    mmsi: int,
    vessel_draft: Optional[float],
    vessel_course: Optional[float],
    track: list[TrackPoint],
    cp: ChokepointGeometry,
    active_transits: dict[tuple[int, int], datetime],
    recent_transit_times: dict[tuple[int, int], datetime],
    now: datetime,
    scan_since: datetime,
    cooldown_hours: float = 12.0,
    max_gap_hours: float = 120.0,
    max_distance_km: float = 1500.0,
    max_implied_speed_knots: float = 35.0,
) -> TrackEvaluationResult:
    """Evaluate a vessel's chronological track against a single chokepoint.

    Combines segment-crossing detection (for dark/sparse AIS) with live polygon
    entry/exit tracking, while preventing duplicate transits via active-state
    tracking and a per-(mmsi, chokepoint) cooldown window.
    """
    result = TrackEvaluationResult(new_transits=[], closed_transits=[], direction_updates=[])
    if not track:
        return result

    key = (mmsi, cp.id)
    cooldown_delta = timedelta(hours=cooldown_hours)

    def _in_cooldown(event_time: datetime) -> bool:
        last_t = recent_transit_times.get(key)
        if last_t is None:
            return False
        return abs((event_time - last_t).total_seconds()) < cooldown_delta.total_seconds()

    # Step 1: Check consecutive position segments that arrived within the scan window
    for idx in range(len(track) - 1):
        p1 = track[idx]
        p2 = track[idx + 1]
        if p2.time < scan_since:
            continue

        match = detect_segment_crossing(
            p1,
            p2,
            cp,
            max_gap_hours=max_gap_hours,
            max_distance_km=max_distance_km,
            max_implied_speed_knots=max_implied_speed_knots,
        )
        if match is None:
            continue

        if key in active_transits:
            # Vessel already has an open polygon transit — confirm/refine direction
            result.direction_updates.append(
                {
                    "mmsi": mmsi,
                    "chokepoint_id": cp.id,
                    "direction": match.direction,
                }
            )
            continue

        if _in_cooldown(match.crossing_time):
            continue

        # If this is the final point and the vessel is currently inside the
        # chokepoint polygon, open the transit so its eventual exit is tracked.
        is_final_point = idx + 1 == len(track) - 1
        p2_inside = (
            is_final_point
            and cp.polygon is not None
            and cp.polygon.contains(Point(p2.lon, p2.lat))
        )

        if p2_inside:
            active_transits[key] = match.crossing_time
            exit_time = None
        else:
            exit_time = match.crossing_time

        recent_transit_times[key] = match.crossing_time
        result.new_transits.append(
            {
                "time": match.crossing_time,
                "chokepoint_id": cp.id,
                "mmsi": mmsi,
                "entry_time": match.crossing_time,
                "exit_time": exit_time,
                "direction": match.direction,
                "transit_duration_min": None,
                "draft_on_entry": p2.draft if p2.draft is not None else vessel_draft,
                "detection_method": match.method,
            }
        )

    # Step 2: Live polygon containment check on the vessel's latest position
    latest = track[-1]
    is_inside = cp.polygon is not None and cp.polygon.contains(Point(latest.lon, latest.lat))

    if is_inside and key not in active_transits:
        if not _in_cooldown(now):
            active_transits[key] = now
            recent_transit_times[key] = now
            course = latest.course if latest.course is not None else vessel_course
            direction = bearing_to_direction(course)
            result.new_transits.append(
                {
                    "time": now,
                    "chokepoint_id": cp.id,
                    "mmsi": mmsi,
                    "entry_time": now,
                    "exit_time": None,
                    "direction": direction,
                    "transit_duration_min": None,
                    "draft_on_entry": latest.draft if latest.draft is not None else vessel_draft,
                    "detection_method": "polygon",
                }
            )
    elif not is_inside and key in active_transits:
        entry_time = active_transits.pop(key)
        transit_duration = max(0.0, (now - entry_time).total_seconds() / 60.0)
        recent_transit_times[key] = now
        plausible_duration = (
            round(transit_duration, 1)
            if 0.0 < transit_duration <= MAX_PLAUSIBLE_TRANSIT_DURATION_MIN
            else None
        )
        result.closed_transits.append(
            {
                "mmsi": mmsi,
                "chokepoint_id": cp.id,
                "exit_time": now,
                "transit_duration_min": plausible_duration,
            }
        )

    return result


def replay_historical_track(
    *,
    mmsi: int,
    vessel_draft: Optional[float],
    track: list[TrackPoint],
    cp: ChokepointGeometry,
    existing_transit_times: Optional[list[datetime]] = None,
    window_start: Optional[datetime] = None,
    cooldown_hours: float = 12.0,
    max_gap_hours: float = 720.0,
    max_distance_km: float = 2500.0,
    max_implied_speed_knots: float = 35.0,
    rejected_counts: Optional[dict[str, int]] = None,
    now: Optional[datetime] = None,
) -> list[dict]:
    """Replay a vessel's full chronological track against one chokepoint.

    Walks point-by-point in time order, combining gate-line / polygon-segment
    crossing detection with polygon entry/exit tracking. Existing transit
    timestamps (if provided) enforce cooldown deduplication so additive
    backfills are idempotent and never double-count previously recorded passes.
    """
    if not track:
        return []

    cooldown_seconds = cooldown_hours * 3600.0
    known_times: list[datetime] = list(existing_transit_times or [])
    emitted: list[dict] = []
    open_transit: Optional[dict] = None

    def _in_cooldown(event_time: datetime) -> bool:
        return any(
            abs((event_time - t).total_seconds()) < cooldown_seconds
            for t in known_times
        )

    has_basin = cp.basin_bounds is not None
    prev_in_poly: Optional[bool] = None
    prev_in_basin: Optional[bool] = None

    for idx, pt in enumerate(track):
        is_inside = cp.contains_polygon(pt.lon, pt.lat)
        in_basin = cp.contains_basin(pt.lon, pt.lat) if has_basin else False

        # 1. Check segment (prev -> pt) for gate-line or polygon-skip crossing
        if idx > 0:
            prev_pt = track[idx - 1]
            match = detect_segment_crossing(
                prev_pt,
                pt,
                cp,
                max_gap_hours=max_gap_hours,
                max_distance_km=max_distance_km,
                max_implied_speed_knots=max_implied_speed_knots,
                rejected_counts=rejected_counts,
                p1_in_basin=prev_in_basin,
                p2_in_basin=in_basin,
                p1_in_poly=prev_in_poly,
                p2_in_poly=is_inside,
            )
            if match is not None:
                if open_transit is not None:
                    if not open_transit["direction"] or open_transit["direction"] == "unknown":
                        open_transit["direction"] = match.direction
                elif _in_cooldown(match.crossing_time):
                    if rejected_counts is not None:
                        rejected_counts["in_cooldown"] = rejected_counts.get("in_cooldown", 0) + 1
                else:
                    known_times.append(match.crossing_time)
                    transit_row = {
                        "time": match.crossing_time,
                        "chokepoint_id": cp.id,
                        "mmsi": mmsi,
                        "entry_time": match.crossing_time,
                        "exit_time": None if is_inside else match.crossing_time,
                        "direction": match.direction,
                        "transit_duration_min": None,
                        "draft_on_entry": pt.draft if pt.draft is not None else vessel_draft,
                        "detection_method": match.method,
                    }
                    if is_inside:
                        open_transit = transit_row
                    else:
                        if window_start is None or transit_row["entry_time"] >= window_start:
                            emitted.append(transit_row)

        # 2. Check polygon containment at pt
        if is_inside and open_transit is None:
            if not _in_cooldown(pt.time):
                known_times.append(pt.time)
                open_transit = {
                    "time": pt.time,
                    "chokepoint_id": cp.id,
                    "mmsi": mmsi,
                    "entry_time": pt.time,
                    "exit_time": None,
                    "direction": bearing_to_direction(pt.course),
                    "transit_duration_min": None,
                    "draft_on_entry": pt.draft if pt.draft is not None else vessel_draft,
                    "detection_method": "polygon",
                }
        elif not is_inside and open_transit is not None:
            duration_min = max(0.0, (pt.time - open_transit["entry_time"]).total_seconds() / 60.0)
            open_transit["exit_time"] = pt.time
            # Only record transit duration if exit happened within a plausible single-transit window (<=72h)
            if 0.0 < duration_min <= min(max_gap_hours * 60.0, MAX_PLAUSIBLE_TRANSIT_DURATION_MIN):
                open_transit["transit_duration_min"] = round(duration_min, 1)
            known_times.append(pt.time)
            if window_start is None or open_transit["entry_time"] >= window_start:
                emitted.append(open_transit)
            open_transit = None

        prev_in_poly = is_inside
        prev_in_basin = in_basin

    # Emit any transit still open at the end of the track (auto-closing stale historical ones)
    if open_transit is not None:
        last_pt_time = track[-1].time
        if now is not None and (
            (now - last_pt_time).total_seconds() > ACTIVE_TRANSIT_SILENCE_HOURS * 3600.0
            or (now - open_transit["entry_time"]).total_seconds() > ACTIVE_TRANSIT_MAX_HOURS * 3600.0
        ):
            open_transit["exit_time"] = last_pt_time
        if window_start is None or open_transit["entry_time"] >= window_start:
            emitted.append(open_transit)

    return emitted


class ChokepointMonitor:
    """Monitors tanker traffic through maritime chokepoints."""

    def __init__(self) -> None:
        self._hydrated: bool = False
        self._last_scan_time: Optional[datetime] = None

    async def run_periodic(self):
        """Run chokepoint monitoring every 2 minutes."""
        while True:
            try:
                await self.monitor()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Chokepoint monitoring error: {e}")
            await asyncio.sleep(120)  # 2 minutes

    async def _expire_stale_open_transits(self, session, now: datetime) -> int:
        """Close open transits (exit_time IS NULL) that exceeded max transit age or vessel silence.

        Prevents vessels that went dark/out-of-coverage inside a chokepoint (or duplicate
        open rows from past runs) from staying permanently "active" and inflating congestion.
        """
        max_age_cutoff = now - timedelta(hours=ACTIVE_TRANSIT_MAX_HOURS)
        silence_cutoff = now - timedelta(hours=ACTIVE_TRANSIT_SILENCE_HOURS)

        expired_rows = (
            await session.execute(
                text("""
                    UPDATE chokepoint_transits ct
                    SET exit_time = CASE
                        WHEN ct.entry_time < :max_age_cutoff THEN ct.entry_time
                        WHEN v.last_seen IS NOT NULL AND v.last_seen > ct.entry_time THEN v.last_seen
                        ELSE ct.entry_time
                    END
                    FROM vessels v
                    WHERE ct.mmsi = v.mmsi
                      AND ct.exit_time IS NULL
                      AND (
                          ct.entry_time < :max_age_cutoff
                          OR v.last_seen IS NULL
                          OR v.last_seen < :silence_cutoff
                      )
                    RETURNING ct.mmsi, ct.chokepoint_id
                """),
                {
                    "max_age_cutoff": max_age_cutoff,
                    "silence_cutoff": silence_cutoff,
                },
            )
        ).all()

        if not expired_rows:
            return 0

        expired_keys = {(r.mmsi, r.chokepoint_id) for r in expired_rows}
        affected_mmsis = list({k[0] for k in expired_keys})
        still_open_rows = (
            await session.execute(
                text("""
                    SELECT DISTINCT mmsi, chokepoint_id
                    FROM chokepoint_transits
                    WHERE exit_time IS NULL
                      AND mmsi = ANY(:mmsis)
                """),
                {"mmsis": affected_mmsis},
            )
        ).all()
        still_open_keys = {(r.mmsi, r.chokepoint_id) for r in still_open_rows}

        for key in expired_keys - still_open_keys:
            _vessels_in_chokepoint.pop(key, None)

        logger.info(
            f"Expired {len(expired_rows)} stale open chokepoint transit(s) "
            f"across {len(expired_keys)} vessel-chokepoint pair(s)."
        )
        return len(expired_rows)

    async def _hydrate_active_transits(self, session) -> None:
        """Load open transits (exit_time IS NULL) from DB on first run after startup."""
        if self._hydrated:
            return
        open_q = (
            select(
                ChokepointTransit.mmsi,
                ChokepointTransit.chokepoint_id,
                ChokepointTransit.entry_time,
            )
            .where(ChokepointTransit.exit_time.is_(None))
            .order_by(ChokepointTransit.entry_time.desc())
        )
        rows = (await session.execute(open_q)).all()
        for row in rows:
            key = (row.mmsi, row.chokepoint_id)
            if key not in _vessels_in_chokepoint:
                _vessels_in_chokepoint[key] = row.entry_time
        self._hydrated = True
        if rows:
            logger.info(f"Hydrated {len(_vessels_in_chokepoint)} active chokepoint transits from database.")

    @staticmethod
    async def _load_chokepoints(session) -> list[ChokepointGeometry]:
        """Load all chokepoints with their Shapely polygon and gate_line geometries."""
        rows = (
            await session.execute(
                text(
                    "SELECT id, name, congestion_threshold, "
                    "ST_AsText(boundary_polygon) AS poly_wkt, "
                    "ST_AsText(gate_line) AS gate_wkt "
                    "FROM chokepoints WHERE boundary_polygon IS NOT NULL"
                )
            )
        ).all()

        geoms: list[ChokepointGeometry] = []
        for row in rows:
            polygon = shapely_wkt.loads(row.poly_wkt) if row.poly_wkt else None
            gate_wkt = row.gate_wkt or DEFAULT_GATE_LINES_WKT.get(row.name)
            gate_line = shapely_wkt.loads(gate_wkt) if gate_wkt else None
            basin_cfg = CLOSED_BASIN_CONFIG.get(row.name)
            geoms.append(
                ChokepointGeometry(
                    id=row.id,
                    name=row.name,
                    congestion_threshold=row.congestion_threshold or 20,
                    polygon=polygon,
                    gate_line=gate_line,
                    basin_polygon=basin_cfg["polygon"] if basin_cfg else None,
                    basin_center=basin_cfg["center"] if basin_cfg else None,
                    basin_outbound_direction=basin_cfg["outbound_direction"] if basin_cfg else "eastbound",
                    basin_inbound_direction=basin_cfg["inbound_direction"] if basin_cfg else "westbound",
                )
            )
        return geoms

    async def monitor(self):
        """Check tanker tracks and positions against chokepoint gate lines and polygons."""
        start_time = time.time()
        stats = {
            "entries": 0,
            "gate_crossings": 0,
            "exits": 0,
            "expired": 0,
            "congestion": 0,
            "low": 0,
        }

        now = datetime.now(timezone.utc)
        if self._last_scan_time is not None:
            # Overlap slightly with previous scan to never drop boundary-timestamp pings
            scan_since = min(
                now - timedelta(minutes=30),
                self._last_scan_time - timedelta(minutes=2),
            )
            # Clamp to 6 hours if worker was paused for a long time
            scan_since = max(scan_since, now - timedelta(hours=6))
        else:
            scan_since = now - timedelta(minutes=30)

        max_gap_hours = float(settings.CHOKEPOINT_MAX_CROSSING_GAP_HOURS)
        max_distance_km = float(settings.CHOKEPOINT_MAX_CROSSING_DISTANCE_KM)
        max_implied_speed_knots = float(settings.CHOKEPOINT_MAX_IMPLIED_SPEED_KNOTS)
        cooldown_hours = float(settings.CHOKEPOINT_TRANSIT_COOLDOWN_HOURS)

        gap_cutoff = scan_since - timedelta(hours=max_gap_hours)
        cooldown_cutoff = now - timedelta(hours=cooldown_hours + max_gap_hours)

        async with async_session() as session:
            stats["expired"] = await self._expire_stale_open_transits(session, now)
            await self._hydrate_active_transits(session)

            chokepoints = await self._load_chokepoints(session)
            if not chokepoints:
                if stats["expired"]:
                    await session.commit()
                self._last_scan_time = now
                return

            # Get commercial tanker vessels with recent positions
            from app.utils.port_zones import commercial_tanker_filter

            vessels_q = select(Vessel).where(
                and_(
                    Vessel.ship_type.in_(settings.AIS_TANKER_TYPES),
                    commercial_tanker_filter(Vessel),
                    Vessel.last_seen >= scan_since,
                    Vessel.last_lat.isnot(None),
                    Vessel.last_lon.isnot(None),
                )
            )
            vessels = (await session.execute(vessels_q)).scalars().all()
            if not vessels:
                if stats["expired"]:
                    await session.commit()
                self._last_scan_time = now
                return

            mmsis = [v.mmsi for v in vessels]

            # Batch-fetch recent positions inside scan window
            recent_pos_rows = (
                await session.execute(
                    text("""
                        SELECT mmsi, time, latitude, longitude, course, draft
                        FROM vessel_positions
                        WHERE mmsi = ANY(:mmsis) AND time >= :scan_since
                        ORDER BY mmsi, time ASC
                    """),
                    {"mmsis": mmsis, "scan_since": scan_since},
                )
            ).all()

            # Batch-fetch the single anchor position right before scan_since
            # (within max_gap_hours) for each vessel so dark-AIS gaps are bridged.
            anchor_pos_rows = (
                await session.execute(
                    text("""
                        SELECT DISTINCT ON (mmsi)
                            mmsi, time, latitude, longitude, course, draft
                        FROM vessel_positions
                        WHERE mmsi = ANY(:mmsis)
                          AND time >= :gap_cutoff
                          AND time < :scan_since
                        ORDER BY mmsi, time DESC
                    """),
                    {"mmsis": mmsis, "gap_cutoff": gap_cutoff, "scan_since": scan_since},
                )
            ).all()

            # Build per-vessel chronological tracks
            tracks: dict[int, list[TrackPoint]] = defaultdict(list)
            for row in anchor_pos_rows:
                tracks[row.mmsi].append(
                    TrackPoint(
                        time=row.time,
                        lat=row.latitude,
                        lon=row.longitude,
                        course=row.course,
                        draft=row.draft,
                    )
                )
            for row in recent_pos_rows:
                tracks[row.mmsi].append(
                    TrackPoint(
                        time=row.time,
                        lat=row.latitude,
                        lon=row.longitude,
                        course=row.course,
                        draft=row.draft,
                    )
                )

            # Ensure each vessel's latest position from `vessels` is included
            for vessel in vessels:
                v_track = tracks[vessel.mmsi]
                if vessel.last_seen is not None and (
                    not v_track or vessel.last_seen > v_track[-1].time
                ):
                    v_track.append(
                        TrackPoint(
                            time=vessel.last_seen,
                            lat=vessel.last_lat,
                            lon=vessel.last_lon,
                            course=vessel.last_course,
                            draft=vessel.draft,
                        )
                    )

            # Batch-fetch most recent transit timestamp per (mmsi, chokepoint_id) for cooldown
            recent_transit_rows = (
                await session.execute(
                    text("""
                        SELECT mmsi, chokepoint_id,
                               MAX(COALESCE(exit_time, entry_time)) AS last_transit_time
                        FROM chokepoint_transits
                        WHERE mmsi = ANY(:mmsis) AND entry_time >= :cooldown_cutoff
                        GROUP BY mmsi, chokepoint_id
                    """),
                    {"mmsis": mmsis, "cooldown_cutoff": cooldown_cutoff},
                )
            ).all()
            recent_transit_times: dict[tuple[int, int], datetime] = {
                (r.mmsi, r.chokepoint_id): r.last_transit_time
                for r in recent_transit_rows
                if r.last_transit_time is not None
            }

            # Evaluate each vessel against each chokepoint in memory (Shapely)
            for vessel in vessels:
                v_track = tracks.get(vessel.mmsi)
                if not v_track:
                    continue

                for cp in chokepoints:
                    eval_res = evaluate_vessel_track(
                        mmsi=vessel.mmsi,
                        vessel_draft=vessel.draft,
                        vessel_course=vessel.last_course,
                        track=v_track,
                        cp=cp,
                        active_transits=_vessels_in_chokepoint,
                        recent_transit_times=recent_transit_times,
                        now=now,
                        scan_since=scan_since,
                        cooldown_hours=cooldown_hours,
                        max_gap_hours=max_gap_hours,
                        max_distance_km=max_distance_km,
                        max_implied_speed_knots=max_implied_speed_knots,
                    )

                    for nt in eval_res.new_transits:
                        c_status, est_bbl = _resolve_transit_cargo(
                            draft_on_entry=nt.get("draft_on_entry"),
                            vessel=vessel,
                        )
                        nt["cargo_status"] = c_status
                        nt["estimated_barrels"] = est_bbl
                        session.add(ChokepointTransit(**nt))
                        stats["entries"] += 1
                        if nt["detection_method"] != "polygon":
                            stats["gate_crossings"] += 1
                        logger.debug(
                            f"Chokepoint TRANSIT ({nt['detection_method']}): "
                            f"{vessel.name} ({vessel.mmsi}) -> {cp.name} "
                            f"({nt['direction']}), draft={nt['draft_on_entry']}, cargo={c_status}"
                        )

                    for upd in eval_res.direction_updates:
                        transit_q = (
                            select(ChokepointTransit)
                            .where(
                                and_(
                                    ChokepointTransit.mmsi == upd["mmsi"],
                                    ChokepointTransit.chokepoint_id == upd["chokepoint_id"],
                                    ChokepointTransit.exit_time.is_(None),
                                )
                            )
                            .order_by(ChokepointTransit.entry_time.desc())
                            .limit(1)
                        )
                        transit = (await session.execute(transit_q)).scalar_one_or_none()
                        if transit and (not transit.direction or transit.direction == "unknown"):
                            transit.direction = upd["direction"]

                    for ct in eval_res.closed_transits:
                        transit_q = (
                            select(ChokepointTransit)
                            .where(
                                and_(
                                    ChokepointTransit.mmsi == ct["mmsi"],
                                    ChokepointTransit.chokepoint_id == ct["chokepoint_id"],
                                    ChokepointTransit.exit_time.is_(None),
                                )
                            )
                            .order_by(ChokepointTransit.entry_time.desc())
                        )
                        open_rows = (await session.execute(transit_q)).scalars().all()
                        if open_rows:
                            open_rows[0].exit_time = ct["exit_time"]
                            open_rows[0].transit_duration_min = ct["transit_duration_min"]
                            for dup in open_rows[1:]:
                                dup.exit_time = dup.entry_time
                                dup.transit_duration_min = None
                        stats["exits"] += 1
                        dur_str = (
                            f" after {ct['transit_duration_min']:.0f} min"
                            if ct.get("transit_duration_min") is not None
                            else ""
                        )
                        logger.debug(
                            f"Chokepoint EXIT: {vessel.name} ({vessel.mmsi}) exited {cp.name}"
                            f"{dur_str}"
                        )

            # Congestion check
            for cp in chokepoints:
                current_count = sum(
                    1 for k in _vessels_in_chokepoint if k[1] == cp.id
                )
                threshold = cp.congestion_threshold or 20

                if current_count > threshold * 1.5:
                    stats["congestion"] += 1
                    logger.debug(
                        f"CONGESTION: {cp.name} has {current_count} vessels "
                        f"(threshold: {threshold})"
                    )
                elif current_count < threshold * 0.5 and current_count > 0:
                    stats["low"] += 1
                    logger.debug(
                        f"UNUSUALLY LOW: {cp.name} has only {current_count} vessels "
                        f"(threshold: {threshold}) — possible disruption"
                    )

            await session.commit()

        self._last_scan_time = now
        duration = time.time() - start_time
        if any(stats.values()):
            logger.info(
                f"Chokepoint scan complete in {duration:.1f}s — "
                f"Active Transits: {len(_vessels_in_chokepoint)}. "
                f"New Entries: {stats['entries']} (Gate Crossings: {stats['gate_crossings']}), "
                f"New Exits: {stats['exits']}, Expired: {stats['expired']}, "
                f"Congestion Warns: {stats['congestion']}, Low Warns: {stats['low']}"
            )
        else:
            logger.info(
                f"Chokepoint scan complete in {duration:.1f}s — "
                f"No new events. Active Transits: {len(_vessels_in_chokepoint)}"
            )

    @staticmethod
    def _replay_batch_tracks(
        tracks: dict[int, list[TrackPoint]],
        vessel_drafts: dict[int, Optional[float]],
        chokepoints: list[ChokepointGeometry],
        cp_bounds: dict[int, tuple[float, float, float, float]],
        existing_by_key: dict[tuple[int, int], list[datetime]],
        *,
        window_start: Optional[datetime],
        cooldown_hours: float,
        max_gap_hours: float,
        max_distance_km: float,
        max_implied_speed_knots: float,
        now: Optional[datetime] = None,
    ) -> tuple[list[tuple[str, dict]], dict[str, dict[str, int]]]:
        """Pure-Python batch replay suitable for execution in a worker thread."""
        emitted: list[tuple[str, dict]] = []
        rejected_by_cp: dict[str, dict[str, int]] = {}

        for mmsi, v_track in tracks.items():
            if not v_track:
                continue
            t_min_lon = min(p.lon for p in v_track)
            t_max_lon = max(p.lon for p in v_track)
            t_min_lat = min(p.lat for p in v_track)
            t_max_lat = max(p.lat for p in v_track)
            v_draft = vessel_drafts.get(mmsi)

            for cp in chokepoints:
                bounds = cp_bounds.get(cp.id)
                if bounds is not None:
                    minx, miny, maxx, maxy = bounds
                    if (
                        t_max_lon < minx
                        or t_min_lon > maxx
                        or t_max_lat < miny
                        or t_min_lat > maxy
                    ):
                        continue

                cp_rejected: dict[str, int] = {}
                new_rows = replay_historical_track(
                    mmsi=mmsi,
                    vessel_draft=v_draft,
                    track=v_track,
                    cp=cp,
                    existing_transit_times=existing_by_key.get((mmsi, cp.id)),
                    window_start=window_start,
                    cooldown_hours=cooldown_hours,
                    max_gap_hours=max_gap_hours,
                    max_distance_km=max_distance_km,
                    max_implied_speed_knots=max_implied_speed_knots,
                    rejected_counts=cp_rejected,
                    now=now,
                )
                if cp_rejected:
                    agg = rejected_by_cp.setdefault(cp.name, {})
                    for reason, cnt in cp_rejected.items():
                        agg[reason] = agg.get(reason, 0) + cnt

                for row_dict in new_rows:
                    emitted.append((cp.name, row_dict))

        return emitted, rejected_by_cp

    async def backfill_transits(
        self,
        *,
        days: Optional[int] = 30,
        replace_existing: bool = False,
        dry_run: bool = False,
        batch_size: int = 200,
        max_gap_hours: Optional[float] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> dict:
        """Recalculate historical chokepoint transits from stored `vessel_positions`.

        Args:
            days: Look back this many days from now (None = all available history).
            replace_existing: If True, deletes existing `chokepoint_transits` in the
                window and rebuilds them cleanly from scratch. If False (default),
                keeps existing rows intact and only inserts missed transits
                (idempotent via cooldown deduplication).
            dry_run: If True, computes counts without writing or deleting rows.
            batch_size: Number of tanker MMSIs processed per DB batch.
            max_gap_hours: Optional override for max AIS gap hours between consecutive points.
            on_progress: Optional callback invoked with live progress stats after each batch.
        """
        start_time = time.time()
        now = datetime.now(timezone.utc)
        effective_max_gap_hours = (
            float(max_gap_hours)
            if max_gap_hours is not None
            else float(settings.CHOKEPOINT_MAX_CROSSING_GAP_HOURS)
        )
        max_gap_hours = effective_max_gap_hours
        max_distance_km = float(settings.CHOKEPOINT_MAX_CROSSING_DISTANCE_KM)
        max_implied_speed_knots = float(settings.CHOKEPOINT_MAX_IMPLIED_SPEED_KNOTS)
        cooldown_hours = float(settings.CHOKEPOINT_TRANSIT_COOLDOWN_HOURS)

        window_start = now - timedelta(days=days) if days is not None else None
        # Fetch slightly earlier positions so dark crossings straddling window_start are caught
        pos_fetch_start = (
            window_start - timedelta(hours=max_gap_hours)
            if window_start is not None
            else None
        )

        stats: dict = {
            "days": days,
            "replace_existing": replace_existing,
            "dry_run": dry_run,
            "vessels_scanned": 0,
            "positions_scanned": 0,
            "deleted_existing": 0,
            "inserted_total": 0,
            "inserted_by_method": {
                "polygon": 0,
                "gate_crossing": 0,
                "polygon_segment": 0,
                "basin_transition": 0,
            },
            "inserted_by_chokepoint": {},
            "rejected_crossings": {},
        }

        async with async_session() as session:
            chokepoints = await self._load_chokepoints(session)
            if not chokepoints:
                return stats

            # Precompute bounding boxes for fast per-vessel filtering
            cp_bounds: dict[int, tuple[float, float, float, float]] = {}
            for cp in chokepoints:
                geoms = [
                    g for g in (cp.polygon, cp.gate_line, cp.basin_polygon) if g is not None
                ]
                if not geoms:
                    continue
                minx = min(g.bounds[0] for g in geoms)
                miny = min(g.bounds[1] for g in geoms)
                maxx = max(g.bounds[2] for g in geoms)
                maxy = max(g.bounds[3] for g in geoms)
                cp_bounds[cp.id] = (minx, miny, maxx, maxy)

            # Find all commercial tankers that have positions in the target window using an EXISTS
            # semi-join on (mmsi, time) so Postgres stops at the first matching row per tanker
            # instead of scanning and deduplicating millions of vessel_positions rows.
            from app.utils.port_zones import (
                COMMERCIAL_TANKER_SQL_PREDICATE,
                MIN_COMMERCIAL_TANKER_DWT,
                MIN_COMMERCIAL_TANKER_LENGTH_M,
            )

            if pos_fetch_start is not None:
                tanker_rows = (
                    await session.execute(
                        text(f"""
                            SELECT v.mmsi, v.draft, v.min_draft, v.max_draft, v.own_empty_draft, v.own_full_draft, v.length, v.beam, v.dwt, v.cargo_status,
                                   v.last_seen, v.last_lat, v.last_lon, v.last_course
                            FROM vessels v
                            WHERE v.ship_type = ANY(:tanker_types)
                              AND {COMMERCIAL_TANKER_SQL_PREDICATE}
                              AND EXISTS (
                                  SELECT 1
                                  FROM vessel_positions vp
                                  WHERE vp.mmsi = v.mmsi
                                    AND vp.time >= :pos_fetch_start
                              )
                        """),
                        {
                            "tanker_types": list(settings.AIS_TANKER_TYPES),
                            "min_tanker_length_m": MIN_COMMERCIAL_TANKER_LENGTH_M,
                            "min_tanker_dwt": MIN_COMMERCIAL_TANKER_DWT,
                            "pos_fetch_start": pos_fetch_start,
                        },
                    )
                ).all()
            else:
                tanker_rows = (
                    await session.execute(
                        text(f"""
                            SELECT v.mmsi, v.draft, v.min_draft, v.max_draft, v.own_empty_draft, v.own_full_draft, v.length, v.beam, v.dwt, v.cargo_status,
                                   v.last_seen, v.last_lat, v.last_lon, v.last_course
                            FROM vessels v
                            WHERE v.ship_type = ANY(:tanker_types)
                              AND {COMMERCIAL_TANKER_SQL_PREDICATE}
                              AND EXISTS (
                                  SELECT 1
                                  FROM vessel_positions vp
                                  WHERE vp.mmsi = v.mmsi
                              )
                        """),
                        {
                            "tanker_types": list(settings.AIS_TANKER_TYPES),
                            "min_tanker_length_m": MIN_COMMERCIAL_TANKER_LENGTH_M,
                            "min_tanker_dwt": MIN_COMMERCIAL_TANKER_DWT,
                        },
                    )
                ).all()

            stats["vessels_scanned"] = len(tanker_rows)
            if on_progress is not None:
                on_progress(
                    {
                        "vessels_scanned": stats["vessels_scanned"],
                        "vessels_processed": 0,
                        "positions_scanned": 0,
                        "inserted_total": 0,
                    }
                )
            if not tanker_rows:
                return stats

            if replace_existing and not dry_run:
                if window_start is not None:
                    del_res = await session.execute(
                        text("DELETE FROM chokepoint_transits WHERE entry_time >= :ws"),
                        {"ws": window_start},
                    )
                else:
                    del_res = await session.execute(text("DELETE FROM chokepoint_transits"))
                stats["deleted_existing"] = del_res.rowcount or 0
                await session.commit()

            # Process tankers in batches to bound memory usage
            for offset in range(0, len(tanker_rows), batch_size):
                batch = tanker_rows[offset : offset + batch_size]
                batch_mmsis = [r.mmsi for r in batch]
                vessel_meta = {r.mmsi: r for r in batch}
                vessel_drafts = {r.mmsi: r.draft for r in batch}

                if pos_fetch_start is not None:
                    pos_rows = (
                        await session.execute(
                            text("""
                                SELECT mmsi, time, latitude, longitude, course, draft
                                FROM vessel_positions
                                WHERE mmsi = ANY(:mmsis)
                                  AND time >= :pos_fetch_start
                                  AND latitude IS NOT NULL
                                  AND longitude IS NOT NULL
                                ORDER BY mmsi, time ASC
                            """),
                            {"mmsis": batch_mmsis, "pos_fetch_start": pos_fetch_start},
                        )
                    ).all()
                else:
                    pos_rows = (
                        await session.execute(
                            text("""
                                SELECT mmsi, time, latitude, longitude, course, draft
                                FROM vessel_positions
                                WHERE mmsi = ANY(:mmsis)
                                  AND latitude IS NOT NULL
                                  AND longitude IS NOT NULL
                                ORDER BY mmsi, time ASC
                            """),
                            {"mmsis": batch_mmsis},
                        )
                    ).all()

                stats["positions_scanned"] += len(pos_rows)
                tracks: dict[int, list[TrackPoint]] = defaultdict(list)
                for row in pos_rows:
                    tracks[row.mmsi].append(
                        TrackPoint(
                            time=row.time,
                            lat=row.latitude,
                            lon=row.longitude,
                            course=row.course,
                            draft=row.draft,
                        )
                    )

                # Append latest position from `vessels` if newer than stored vessel_positions
                for mmsi, meta in vessel_meta.items():
                    if (
                        meta.last_seen is not None
                        and meta.last_lat is not None
                        and meta.last_lon is not None
                    ):
                        v_track = tracks[mmsi]
                        if not v_track or meta.last_seen > v_track[-1].time:
                            v_track.append(
                                TrackPoint(
                                    time=meta.last_seen,
                                    lat=meta.last_lat,
                                    lon=meta.last_lon,
                                    course=meta.last_course,
                                    draft=meta.draft,
                                )
                            )

                # Load existing transits for cooldown deduplication when additive
                existing_by_key: dict[tuple[int, int], list[datetime]] = defaultdict(list)
                if not replace_existing:
                    if pos_fetch_start is not None:
                        ex_rows = (
                            await session.execute(
                                text("""
                                    SELECT mmsi, chokepoint_id, entry_time
                                    FROM chokepoint_transits
                                    WHERE mmsi = ANY(:mmsis) AND entry_time >= :since
                                """),
                                {"mmsis": batch_mmsis, "since": pos_fetch_start},
                            )
                        ).all()
                    else:
                        ex_rows = (
                            await session.execute(
                                text("""
                                    SELECT mmsi, chokepoint_id, entry_time
                                    FROM chokepoint_transits
                                    WHERE mmsi = ANY(:mmsis)
                                """),
                                {"mmsis": batch_mmsis},
                            )
                        ).all()
                    for r in ex_rows:
                        existing_by_key[(r.mmsi, r.chokepoint_id)].append(r.entry_time)

                emitted, rejected_by_cp = await asyncio.to_thread(
                    self._replay_batch_tracks,
                    tracks,
                    vessel_drafts,
                    chokepoints,
                    cp_bounds,
                    existing_by_key,
                    window_start=window_start,
                    cooldown_hours=cooldown_hours,
                    max_gap_hours=max_gap_hours,
                    max_distance_km=max_distance_km,
                    max_implied_speed_knots=max_implied_speed_knots,
                    now=now,
                )

                for cp_name, cp_rejected in rejected_by_cp.items():
                    agg = stats["rejected_crossings"].setdefault(cp_name, {})
                    for reason, cnt in cp_rejected.items():
                        agg[reason] = agg.get(reason, 0) + cnt

                batch_inserts: list[ChokepointTransit] = []
                for cp_name, row_dict in emitted:
                    stats["inserted_total"] += 1
                    method = row_dict["detection_method"]
                    stats["inserted_by_method"][method] = (
                        stats["inserted_by_method"].get(method, 0) + 1
                    )
                    stats["inserted_by_chokepoint"][cp_name] = (
                        stats["inserted_by_chokepoint"].get(cp_name, 0) + 1
                    )
                    if not dry_run:
                        meta = vessel_meta.get(row_dict.get("mmsi"))
                        if meta is not None:
                            c_status, est_bbl = _resolve_transit_cargo(
                                draft_on_entry=row_dict.get("draft_on_entry"),
                                vessel=meta,
                            )
                            row_dict["cargo_status"] = c_status
                            row_dict["estimated_barrels"] = est_bbl
                        batch_inserts.append(ChokepointTransit(**row_dict))

                if batch_inserts and not dry_run:
                    session.add_all(batch_inserts)
                    await session.commit()

                if on_progress is not None:
                    on_progress(
                        {
                            "vessels_scanned": stats["vessels_scanned"],
                            "vessels_processed": min(offset + len(batch), stats["vessels_scanned"]),
                            "positions_scanned": stats["positions_scanned"],
                            "inserted_total": stats["inserted_total"],
                        }
                    )

        stats["duration_sec"] = round(time.time() - start_time, 2)
        logger.info(
            f"Chokepoint backfill complete in {stats['duration_sec']}s — "
            f"vessels={stats['vessels_scanned']}, positions={stats['positions_scanned']}, "
            f"deleted={stats['deleted_existing']}, inserted={stats['inserted_total']} "
            f"({stats['inserted_by_method']})"
        )
        return stats

    @staticmethod
    def _determine_direction(course: float | None) -> str:
        """Determine compass direction from course angle."""
        return bearing_to_direction(course)


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(
        description="Backfill historical chokepoint transits using hybrid gate-line + polygon detection."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of past days to replay (default: 30). Ignored if --all is set.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Replay all available vessel_positions history.",
    )
    parser.add_argument(
        "--replace-existing",
        action="store_true",
        help="Delete existing chokepoint_transits in the window before rebuilding.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute backfill stats without modifying the database.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    async def _run_cli():
        monitor = ChokepointMonitor()
        res = await monitor.backfill_transits(
            days=None if args.all else args.days,
            replace_existing=args.replace_existing,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2))

    asyncio.run(_run_cli())

