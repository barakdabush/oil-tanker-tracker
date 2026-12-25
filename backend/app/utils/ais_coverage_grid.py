"""Where do we actually hear tankers? An empirical AIS coverage grid, and what a silence means.

A 1° cell is *covered* when our feeds delivered tanker positions there in at least
``min_active_share`` of the hours in the lookback window. Coverage is measured from our own
data, so it follows whatever sources and subscription boxes are live.

When a tanker falls silent we only call it dark if we would have expected to hear it:
- last position in an uncovered cell -> out of coverage;
- within NEAR_PORT_KM of a port or of its destination -> dark (it most likely arrived; we do
  not project it out to sea);
- moving: dead-reckon along its motion; leaving covered cells -> out of coverage. The motion
  comes from its own track over the last few hours when we have one (``track_motion``), since
  the reported course is often stale or wrong near ports; else from reported speed/course;
- otherwise (stopped, or its projected track stays inside coverage) -> dark.

Reasons (stored on the gap and shown in the UI): last_position_uncovered,
sailed_out_of_coverage, silent_near_port, silent_inside_coverage, silent_while_stationary,
silent_motion_unknown, coverage_unknown.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Sequence

EARTH_RADIUS_KM = 6371.0088
KNOT_KMH = 1.852

MOVING_MIN_KNOTS = 3.0      # below this the ship is treated as stationary
MAX_PROJECTION_HOURS = 48.0  # dead reckoning beyond this is meaningless
PATH_STEP_KM = 25.0
NEAR_PORT_KM = 25.0          # silent this close to a port or its destination: it likely arrived
TRACK_LOOKBACK_H = 3.0       # motion is measured over at most this much of the track ...
TRACK_MIN_SPAN_H = 1.0 / 3.0  # ... and at least this much (shorter spans are GPS jitter)

Cell = tuple[int, int]


def cell_of(lat: float, lon: float) -> Cell:
    lon = ((lon + 180.0) % 360.0) - 180.0
    return (math.floor(lat), math.floor(lon))


def destination(lat: float, lon: float, bearing_deg: float, distance_km: float) -> tuple[float, float]:
    """Great-circle destination point."""
    d = distance_km / EARTH_RADIUS_KM
    b = math.radians(bearing_deg)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    lon2 = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return math.degrees(p2), lon2


def projected_path(
    lat: float, lon: float, speed_kn: float, course_deg: float, hours: float
) -> list[tuple[float, float]]:
    """Points every PATH_STEP_KM along the dead-reckoned track, start excluded, end included."""
    dist = speed_kn * KNOT_KMH * min(max(hours, 0.0), MAX_PROJECTION_HOURS)
    if dist <= 0:
        return []
    steps = max(1, math.ceil(dist / PATH_STEP_KM))
    return [destination(lat, lon, course_deg, dist * i / steps) for i in range(1, steps + 1)]


@dataclass(frozen=True)
class CoverageGrid:
    covered: frozenset[Cell]

    @classmethod
    def from_cells(
        cls, rows: Iterable[tuple[int, int, int]], window_hours: float, min_active_share: float
    ) -> "CoverageGrid":
        """rows: (cell_lat, cell_lon, active_hours) over a window of ``window_hours``."""
        need = window_hours * min_active_share
        return cls(frozenset((int(a), int(b)) for a, b, h in rows if h >= need))

    def is_empty(self) -> bool:
        return not self.covered

    def is_covered(self, lat: float, lon: float) -> bool:
        return cell_of(lat, lon) in self.covered


def classify_silence(
    grid: CoverageGrid,
    lat: Optional[float],
    lon: Optional[float],
    speed_kn: Optional[float],
    course_deg: Optional[float],
    silent_hours: float,
    *,
    near_port: bool = False,
) -> tuple[str, str]:
    """Return ("dark" | "out_of_coverage", reason) for a tanker silent for ``silent_hours``.

    ``speed_kn``/``course_deg`` should be the track-derived motion when available.
    ``near_port``: last position within NEAR_PORT_KM of a port or of its destination.
    """
    if grid.is_empty() or lat is None or lon is None:
        return "dark", "coverage_unknown"
    if not grid.is_covered(lat, lon):
        return "out_of_coverage", "last_position_uncovered"
    if near_port:
        return "dark", "silent_near_port"
    if speed_kn is None:
        return "dark", "silent_motion_unknown"
    spd = speed_kn
    if spd >= MOVING_MIN_KNOTS and course_deg is not None and 0.0 <= course_deg < 360.0:
        for plat, plon in projected_path(lat, lon, spd, course_deg, silent_hours):
            if not grid.is_covered(plat, plon):
                return "out_of_coverage", "sailed_out_of_coverage"
        return "dark", "silent_inside_coverage"
    return "dark", "silent_while_stationary"


def track_motion(points: Sequence[tuple[datetime, float, float]]) -> Optional[tuple[float, float]]:
    """(speed_kn, course_deg) over the ship's last TRACK_LOOKBACK_H of positions.

    ``points`` are (time, lat, lon) in time order, ending with the last position heard. The
    reference is the earliest point at most TRACK_LOOKBACK_H and at least TRACK_MIN_SPAN_H
    before the last one. Returns None when no such point exists.
    """
    if len(points) < 2:
        return None
    t_end, lat_end, lon_end = points[-1]
    for t, lat, lon in points:
        span_h = (t_end - t).total_seconds() / 3600.0
        if span_h > TRACK_LOOKBACK_H:
            continue
        if span_h < TRACK_MIN_SPAN_H:
            return None
        dist_km = _haversine_km(lat, lon, lat_end, lon_end)
        return dist_km / KNOT_KMH / span_h, _initial_bearing(lat, lon, lat_end, lon_end)
    return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0
