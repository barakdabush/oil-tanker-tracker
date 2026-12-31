"""Likely sea route of a ship while we could not hear it. For drawing only: never store it as positions."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from itertools import pairwise
from threading import Lock
from typing import Optional

from app.schemas import RouteLeg
from app.services.sea_router import KM_PER_NM, compute_sea_route
from app.utils.geo import haversine_km

Route = tuple[tuple[float, float], ...]

_MIN_DISTANCE_KM = 50.0  # The network of sea lanes is too coarse for a shorter trip
_MAX_SPEED_KNOTS = 25.0
_USUAL_MAX_SPEED_KNOTS = 16.0  # A tanker rarely sails faster, so another way must fit at this speed
_load_lock = Lock()  # Two first calls at once would load the sea-lane network twice


@lru_cache(maxsize=1000)
def _sea_route(
    from_lat: float, from_lon: float, to_lat: float, to_lon: float, avoid: tuple[str, ...] = ()
) -> tuple[Optional[Route], float]:
    """The route and its length in km."""
    with _load_lock:
        result = compute_sea_route(from_lat, from_lon, to_lat, to_lon, avoid)
    if result.route_type != "searoute":
        return None, 0.0
    route = tuple((lat, lon) for lat, lon in result.coordinates_latlon)
    return route, sum(haversine_km(*a, *b) for a, b in pairwise(route))


def estimate_route(leg: RouteLeg) -> Optional[Route]:
    """None when there is no sea route, or none the ship could have sailed in the time it was silent."""
    ends = _ends(leg)
    if haversine_km(*ends) < _MIN_DISTANCE_KM:
        return None
    route, length_km = _sea_route(*ends)
    return route if length_km <= leg.hours * _MAX_SPEED_KNOTS * KM_PER_NM else None


def other_route(leg: RouteLeg, *avoid: str) -> Optional[Route]:
    """A sea route around these passages that the ship could also have sailed at a usual speed."""
    route, length_km = _sea_route(*_ends(leg), avoid)
    return route if length_km <= leg.hours * _USUAL_MAX_SPEED_KNOTS * KM_PER_NM else None


def _ends(leg: RouteLeg) -> list[float]:
    return [round(value, 3) for value in (leg.from_lat, leg.from_lon, leg.to_lat, leg.to_lon)]


def estimate_routes(legs: Sequence[RouteLeg]) -> list[Optional[Route]]:
    """Slow the first time (it loads the sea lanes), so call it off the event loop."""
    return [estimate_route(leg) for leg in legs]
