"""Geographic utility functions."""

import math
from datetime import datetime, timezone
from typing import Callable, Optional, TypeVar

from shapely.geometry import LineString, MultiPoint, Point, Polygon

EARTH_RADIUS_KM = 6371.0
NAUTICAL_MILE_KM = 1.852
MAX_PLAUSIBLE_TANKER_SPEED_KNOTS = 40.0
POSITION_JITTER_GRACE_KM = 5.0
NULL_ISLAND_EPSILON_DEG = 0.001
ISOLATED_EXCURSION_MIN_KM = 1000.0
ISOLATED_EXCURSION_SPAN_RATIO = 0.3
SHORT_SPIKE_MIN_KM = 5.0
SHORT_SPIKE_MAX_SPAN_KM = 0.5
SHORT_SPIKE_MAX_WINDOW_HOURS = 3.0
# A stationary vessel / impossible-SOG boomerang can span a long AIS reporting gap (e.g. 02:35 -> 05:40)
SHORT_SPIKE_EXTENDED_WINDOW_HOURS = 6.0
SHORT_SPIKE_STATIONARY_KNOTS = 1.5
SHORT_SPIKE_IMPOSSIBLE_SOG_KNOTS = 25.0
SHORT_SPIKE_LARGE_JUMP_KM = 10.0
SHORT_SPIKE_LARGE_WINDOW_HOURS = 2.0
BOOMERANG_MIN_JUMP_KM = 15.0
BOOMERANG_SPAN_RATIO = 0.20
BOOMERANG_IMPOSSIBLE_AVG_KNOTS = 20.0
BOOMERANG_STATIONARY_APEX_KNOTS = 1.5
BOOMERANG_STATIONARY_MIN_AVG_KNOTS = 10.0

T = TypeVar("T")


def _ensure_utc(dt: datetime) -> datetime:
    """Return a timezone-aware UTC datetime so naive/aware subtractions never raise TypeError."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def is_valid_coordinate(lat: Optional[float], lon: Optional[float]) -> bool:
    """Return True if (lat, lon) is a finite, in-range, non-Null-Island coordinate."""
    if lat is None or lon is None:
        return False
    if isinstance(lat, bool) or isinstance(lon, bool):
        return False
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False
    if math.isnan(lat) or math.isinf(lat) or math.isnan(lon) or math.isinf(lon):
        return False
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
        return False
    if abs(lat) < NULL_ISLAND_EPSILON_DEG and abs(lon) < NULL_ISLAND_EPSILON_DEG:
        return False
    return True


def known_speed(speed: Optional[float]) -> Optional[float]:
    """The speed over ground, or None when the report has none that can be true.

    AIS sends 102.3 for "not available", and some feeds pass that on as if it were a speed.
    """
    if speed is None or not 0.0 <= speed <= MAX_PLAUSIBLE_TANKER_SPEED_KNOTS:  # Also false for NaN
        return None
    return speed


# The same for a raw SELECT from vessel_positions, whose old rows still hold such values
KNOWN_SPEED_SQL = f"CASE WHEN speed BETWEEN 0 AND {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS} THEN speed END"


def is_plausible_move(
    prev_lat: float,
    prev_lon: float,
    prev_time: datetime,
    lat: float,
    lon: float,
    timestamp: datetime,
    *,
    max_speed_knots: float = MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
    jitter_km: float = POSITION_JITTER_GRACE_KM,
) -> bool:
    """Check whether moving from (prev_lat, prev_lon, prev_time) to (lat, lon, timestamp) is physically plausible."""
    dist_km = haversine_km(prev_lat, prev_lon, lat, lon)
    if dist_km <= jitter_km:
        return True
    dt_seconds = (_ensure_utc(timestamp) - _ensure_utc(prev_time)).total_seconds()
    if dt_seconds <= 0:
        return False
    dt_hours = max(dt_seconds, 1.0) / 3600.0
    implied_knots = (dist_km / NAUTICAL_MILE_KM) / dt_hours
    return implied_knots <= max_speed_knots


def despike_positions(
    positions: list[T],
    *,
    get_lat: Callable[[T], Optional[float]] = lambda p: p.latitude,
    get_lon: Callable[[T], Optional[float]] = lambda p: p.longitude,
    get_time: Callable[[T], datetime] = lambda p: p.time,
    get_speed: Callable[[T], Optional[float]] = lambda p: getattr(p, "speed", None),
    max_speed_knots: float = MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
    jitter_km: float = POSITION_JITTER_GRACE_KM,
    quorum: int = 3,
    isolated_excursion_km: float = ISOLATED_EXCURSION_MIN_KM,
) -> tuple[list[T], list[T]]:
    """Filter invalid coordinates, impossible-speed jumps, and isolated V-spikes from a chronological track.

    Returns ``(clean_positions, rejected_positions)``.
    Pass 1 (speed + quorum):
    - Drops invalid / Null Island coordinates.
    - Rejects isolated 1–2 point GPS-spoofing / NMEA-corruption spikes exceeding ``max_speed_knots``.
    - Replaces a corrupted initial point once >=2 consistent points establish the real track.
    - Allows genuine relocations once ``quorum`` consecutive consistent reports agree.
    Pass 2 (isolated long-range V-spike):
    - Rejects 1–2 point cross-region excursions (e.g. MMSI collision in another chokepoint after a
      multi-day gap, where straight-line ``dist / dt`` falls below ``max_speed_knots``) when the
      excursion jumps > ``isolated_excursion_km`` away and immediately returns near the prior region.
    Pass 3 (short- and medium-range single-point GPS-jamming boomerang):
    - Rejects an isolated 1-point excursion jumping >=5 km out and returning within <=0.5 km of the
      preceding point in <=3h (or <=6h if stationary/impossible SOG) when a physical contradiction
      holds, or a medium-range >=15 km out-and-back teleport returning within <=20% of the jump
      distance in <=6h that requires >=20 kn average speed (or >=10 kn while reporting <=1.5 kn at
      the spoofed apex).
    """
    accepted: list[T] = []
    rejected: list[T] = []
    pending: list[T] = []

    for pt in positions:
        lat = get_lat(pt)
        lon = get_lon(pt)
        if not is_valid_coordinate(lat, lon):
            rejected.append(pt)
            continue

        ts = get_time(pt)
        if not accepted:
            accepted.append(pt)
            continue

        last = accepted[-1]
        if is_plausible_move(
            get_lat(last),  # type: ignore[arg-type]
            get_lon(last),  # type: ignore[arg-type]
            get_time(last),
            lat,  # type: ignore[arg-type]
            lon,  # type: ignore[arg-type]
            ts,
            max_speed_knots=max_speed_knots,
            jitter_km=jitter_km,
        ):
            if pending:
                rejected.extend(pending)
                pending = []
            accepted.append(pt)
            continue

        # Implied speed from last trusted point is impossible — check if consistent with pending cluster
        if pending and is_plausible_move(
            get_lat(pending[-1]),  # type: ignore[arg-type]
            get_lon(pending[-1]),  # type: ignore[arg-type]
            get_time(pending[-1]),
            lat,  # type: ignore[arg-type]
            lon,  # type: ignore[arg-type]
            ts,
            max_speed_knots=max_speed_knots,
            jitter_km=jitter_km,
        ):
            pending.append(pt)
        else:
            if pending:
                rejected.extend(pending)
            pending = [pt]

        if len(accepted) < quorum and len(pending) > len(accepted):
            # Initial point(s) were the outlier; replace with the consistent cluster
            rejected.extend(accepted)
            accepted = pending
            pending = []
        elif len(pending) >= quorum:
            # Quorum reached: vessel genuinely relocated or recovered from corrupted history
            accepted.extend(pending)
            pending = []

    if pending:
        rejected.extend(pending)

    # Pass 2: remove isolated 1–2 point long-range out-and-back V-spikes (e.g. MMSI collision after a multi-day gap)
    if isolated_excursion_km > 0 and len(accepted) >= 3:
        changed = True
        while changed and len(accepted) >= 3:
            changed = False
            for spike_len in (1, 2):
                i = 1
                while i + spike_len < len(accepted):
                    prev_pt = accepted[i - 1]
                    first_pt = accepted[i]
                    last_pt = accepted[i + spike_len - 1]
                    next_pt = accepted[i + spike_len]
                    d_prev = haversine_km(
                        get_lat(prev_pt),  # type: ignore[arg-type]
                        get_lon(prev_pt),  # type: ignore[arg-type]
                        get_lat(first_pt),  # type: ignore[arg-type]
                        get_lon(first_pt),  # type: ignore[arg-type]
                    )
                    d_next = haversine_km(
                        get_lat(last_pt),  # type: ignore[arg-type]
                        get_lon(last_pt),  # type: ignore[arg-type]
                        get_lat(next_pt),  # type: ignore[arg-type]
                        get_lon(next_pt),  # type: ignore[arg-type]
                    )
                    d_span = haversine_km(
                        get_lat(prev_pt),  # type: ignore[arg-type]
                        get_lon(prev_pt),  # type: ignore[arg-type]
                        get_lat(next_pt),  # type: ignore[arg-type]
                        get_lon(next_pt),  # type: ignore[arg-type]
                    )
                    if (
                        d_prev > isolated_excursion_km
                        and d_next > isolated_excursion_km
                        and d_span < ISOLATED_EXCURSION_SPAN_RATIO * min(d_prev, d_next)
                    ):
                        rejected.extend(accepted[i : i + spike_len])
                        del accepted[i : i + spike_len]
                        changed = True
                    else:
                        i += 1

    # Pass 3: Short-range single-point GPS-jamming boomerang spike (backtested with 0 FP over 7d fleet)
    if len(accepted) >= 3:
        changed = True
        while changed and len(accepted) >= 3:
            changed = False
            i = 1
            while i + 1 < len(accepted):
                prev_pt = accepted[i - 1]
                mid_pt = accepted[i]
                next_pt = accepted[i + 1]
                dt_total_h = (
                    _ensure_utc(get_time(next_pt)) - _ensure_utc(get_time(prev_pt))
                ).total_seconds() / 3600.0
                if 0 < dt_total_h <= SHORT_SPIKE_EXTENDED_WINDOW_HOURS:
                    d_prev = haversine_km(
                        get_lat(prev_pt),  # type: ignore[arg-type]
                        get_lon(prev_pt),  # type: ignore[arg-type]
                        get_lat(mid_pt),  # type: ignore[arg-type]
                        get_lon(mid_pt),  # type: ignore[arg-type]
                    )
                    d_next = haversine_km(
                        get_lat(mid_pt),  # type: ignore[arg-type]
                        get_lon(mid_pt),  # type: ignore[arg-type]
                        get_lat(next_pt),  # type: ignore[arg-type]
                        get_lon(next_pt),  # type: ignore[arg-type]
                    )
                    d_span = haversine_km(
                        get_lat(prev_pt),  # type: ignore[arg-type]
                        get_lon(prev_pt),  # type: ignore[arg-type]
                        get_lat(next_pt),  # type: ignore[arg-type]
                        get_lon(next_pt),  # type: ignore[arg-type]
                    )
                    prev_sog = get_speed(prev_pt)
                    mid_sog = get_speed(mid_pt)
                    next_sog = get_speed(next_pt)
                    short_return_boomerang = (
                        d_prev >= SHORT_SPIKE_MIN_KM
                        and d_next >= SHORT_SPIKE_MIN_KM
                        and d_span <= SHORT_SPIKE_MAX_SPAN_KM
                    )
                    if short_return_boomerang:
                        both_stationary = (
                            prev_sog is not None
                            and next_sog is not None
                            and prev_sog <= SHORT_SPIKE_STATIONARY_KNOTS
                            and next_sog <= SHORT_SPIKE_STATIONARY_KNOTS
                        )
                        impossible_sog = (
                            mid_sog is not None
                            and mid_sog >= SHORT_SPIKE_IMPOSSIBLE_SOG_KNOTS
                        )
                        large_fast_teleport = (
                            d_prev >= SHORT_SPIKE_LARGE_JUMP_KM
                            and d_next >= SHORT_SPIKE_LARGE_JUMP_KM
                            and dt_total_h <= SHORT_SPIKE_LARGE_WINDOW_HOURS
                        )
                        if impossible_sog or both_stationary or (
                            large_fast_teleport and dt_total_h <= SHORT_SPIKE_MAX_WINDOW_HOURS
                        ):
                            rejected.append(mid_pt)
                            del accepted[i]
                            changed = True
                            continue

                    # Medium-range GNSS teleport boomerang (e.g. 48 km out & back in ~2h with
                    # minor anchor drift >0.5 km, requiring >20 kn round-trip or >10 kn while
                    # reporting <=1.5 kn at the spoofed apex).
                    min_leg_km = min(d_prev, d_next)
                    if (
                        min_leg_km >= BOOMERANG_MIN_JUMP_KM
                        and d_span <= BOOMERANG_SPAN_RATIO * min_leg_km
                    ):
                        avg_rt_knots = ((d_prev + d_next) / NAUTICAL_MILE_KM) / dt_total_h
                        stationary_apex_contradiction = (
                            mid_sog is not None
                            and mid_sog <= BOOMERANG_STATIONARY_APEX_KNOTS
                            and avg_rt_knots >= BOOMERANG_STATIONARY_MIN_AVG_KNOTS
                        )
                        if avg_rt_knots >= BOOMERANG_IMPOSSIBLE_AVG_KNOTS or stationary_apex_contradiction:
                            rejected.append(mid_pt)
                            del accepted[i]
                            changed = True
                            continue
                i += 1

    # Pass 4: duplicate-MMSI / interleaved dual-source tracks (two hulls or two feeds sharing one MMSI).
    # Several impossible-speed transitions mean the track alternates between distant clusters, which the
    # quorum logic cannot untangle. Keep the chain that is physically consistent with the LATEST fix
    # (the position shown on the map) by walking backwards and dropping points that cannot connect to it.
    if len(accepted) >= 4:
        impossible = 0
        for prev_pt, cur_pt in zip(accepted, accepted[1:]):
            if not is_plausible_move(
                get_lat(prev_pt),  # type: ignore[arg-type]
                get_lon(prev_pt),  # type: ignore[arg-type]
                get_time(prev_pt),
                get_lat(cur_pt),  # type: ignore[arg-type]
                get_lon(cur_pt),  # type: ignore[arg-type]
                get_time(cur_pt),
                max_speed_knots=max_speed_knots,
                jitter_km=jitter_km,
            ):
                impossible += 1
        if impossible >= 2:
            chain = [accepted[-1]]
            dropped: list[T] = []
            for pt in reversed(accepted[:-1]):
                anchor = chain[-1]
                if is_plausible_move(
                    get_lat(pt),  # type: ignore[arg-type]
                    get_lon(pt),  # type: ignore[arg-type]
                    get_time(pt),
                    get_lat(anchor),  # type: ignore[arg-type]
                    get_lon(anchor),  # type: ignore[arg-type]
                    get_time(anchor),
                    max_speed_knots=max_speed_knots,
                    jitter_km=jitter_km,
                ):
                    chain.append(pt)
                else:
                    dropped.append(pt)
            chain.reverse()
            rejected.extend(dropped)
            accepted = chain

    return accepted, rejected


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate the great circle distance in kilometers between two points."""
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    a = min(1.0, max(0.0, a))
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate the initial compass bearing (0-360 deg, 0=North) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


# Slower than this, the course over ground is mostly GPS noise
MIN_SPEED_FOR_COURSE_KN = 2.0


def bow_direction(
    heading: Optional[float], course: Optional[float], speed: Optional[float]
) -> Optional[float]:
    """Where the bow points, in degrees: the true heading, else the course of a moving ship.

    None when the report does not tell (AIS sends 511 for no heading and 360 for no course).
    """
    if heading is not None and 0 <= heading < 360:
        return float(heading)
    if course is not None and 0 <= course < 360 and (speed or 0) >= MIN_SPEED_FOR_COURSE_KN:
        return round(float(course))
    return None


def bearing_to_direction(course: Optional[float]) -> str:
    """Convert a compass bearing/course angle (0-360 deg) to a cardinal direction label."""
    if course is None:
        return "unknown"
    course = course % 360.0
    if 315 <= course or course < 45:
        return "northbound"
    if 45 <= course < 135:
        return "eastbound"
    if 135 <= course < 225:
        return "southbound"
    return "westbound"


def _intersection_fraction(segment: LineString, geom) -> Optional[float]:
    """Return normalized distance [0.0, 1.0] along `segment` where it intersects `geom`."""
    if segment.length == 0.0:
        return None
    if not segment.intersects(geom):
        return None

    inter = segment.intersection(geom)
    if inter.is_empty:
        return None

    if isinstance(inter, Point):
        frac = segment.project(inter, normalized=True)
    elif isinstance(inter, MultiPoint):
        frac = min(segment.project(pt, normalized=True) for pt in inter.geoms)
    else:
        # Overlapping LineString / GeometryCollection — use representative midpoint
        frac = segment.project(inter.centroid, normalized=True)

    return max(0.0, min(1.0, float(frac)))


def segment_crosses_linestring(
    p1_lon: float,
    p1_lat: float,
    p2_lon: float,
    p2_lat: float,
    gate_line: LineString,
) -> Optional[float]:
    """Check if the segment (p1 -> p2) crosses `gate_line`.

    Returns the normalized intersection fraction in [0.0, 1.0] along (p1 -> p2),
    or None if the segment does not intersect the gate line.
    """
    if p1_lon == p2_lon and p1_lat == p2_lat:
        return None
    segment = LineString([(p1_lon, p1_lat), (p2_lon, p2_lat)])
    return _intersection_fraction(segment, gate_line)


def segment_intersects_polygon(
    p1_lon: float,
    p1_lat: float,
    p2_lon: float,
    p2_lat: float,
    polygon: Polygon,
) -> Optional[float]:
    """Check if the segment (p1 -> p2) passes through `polygon`.

    Returns the normalized fraction in [0.0, 1.0] of the intersection midpoint
    along (p1 -> p2), or None if the segment does not intersect the polygon.
    """
    if p1_lon == p2_lon and p1_lat == p2_lat:
        return None
    segment = LineString([(p1_lon, p1_lat), (p2_lon, p2_lat)])
    return _intersection_fraction(segment, polygon)

