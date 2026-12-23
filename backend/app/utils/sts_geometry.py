"""Is one tanker lying alongside another, and is the pair floating free?

A fixed centre-to-centre limit misses large ships: two VLCCs are about 60 m wide, so their
AIS antennas sit 60-75 m apart while the hulls touch. These rules scale with hull size and
require the hulls to be parallel.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Optional

from app.config import settings
from app.types.sts import HullFix
from app.utils.geo import haversine_km

_DEFAULT_LENGTH_M = 150.0
_LENGTH_TO_BEAM = 6.0


def is_valid_heading(heading: Optional[float]) -> bool:
    """AIS sends 511 when there is no heading."""
    return heading is not None and 0.0 <= heading < 360.0


def heading_difference_deg(a: float, b: float) -> float:
    """Angle between two hull axes, 0-90: facing opposite ways is still parallel."""
    return abs((a - b + 90.0) % 180.0 - 90.0)


def _length(hull: HullFix) -> float:
    return hull.length or _DEFAULT_LENGTH_M


def _beam(hull: HullFix) -> float:
    return hull.beam or _length(hull) / _LENGTH_TO_BEAM


def _max_across_m(a: HullFix, b: HullFix) -> float:
    return (_beam(a) + _beam(b)) / 2.0 + settings.STS_ALONGSIDE_GAP_M


def _max_along_m(a: HullFix, b: HullFix) -> float:
    return max(_length(a), _length(b)) / 2.0 + settings.STS_ALONGSIDE_OFFSET_M


def max_alongside_distance_m(a: HullFix, b: HullFix) -> float:
    """Farthest the two antennas can be while the hulls are still alongside."""
    return math.hypot(_max_across_m(a, b), _max_along_m(a, b))


def is_alongside(a: HullFix, b: HullFix) -> bool:
    """Parallel hulls, side by side. False when either heading is missing."""
    if not (is_valid_heading(a.heading) and is_valid_heading(b.heading)):
        return False
    if heading_difference_deg(a.heading, b.heading) > settings.STS_MAX_HEADING_DIFF_DEG:
        return False
    north = (b.lat - a.lat) * 111_320.0
    east = ((b.lon - a.lon + 180.0) % 360.0 - 180.0) * 111_320.0 * math.cos(math.radians(a.lat))
    bow = math.radians(a.heading)
    along = north * math.cos(bow) + east * math.sin(bow)
    across = -north * math.sin(bow) + east * math.cos(bow)
    return abs(across) <= _max_across_m(a, b) and abs(along) <= _max_along_m(a, b)


def distance_m(a: HullFix, b: HullFix) -> float:
    return haversine_km(a.lat, a.lon, b.lat, b.lon) * 1000.0


def heading_swing_deg(headings: Iterable[Optional[float]]) -> Optional[float]:
    """Width of the arc the bow covered. None with too few reports to judge.

    A ship at anchor turns with wind and tide; one tied to a jetty cannot.
    """
    valid = [h for h in headings if is_valid_heading(h)]
    if len(valid) < settings.STS_MIN_SWING_SAMPLES:
        return None
    arc = sorted(valid)
    largest_gap = max((arc[(i + 1) % len(arc)] - arc[i]) % 360.0 for i in range(len(arc)))
    return 360.0 - largest_gap if len(set(arc)) > 1 else 0.0
