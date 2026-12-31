"""Maritime sea-lane routing using ``searoute`` with polyline simplification and fallback."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Optional

from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

KM_PER_NM = 1.852
DIRECT_ROUTING_FACTOR = 1.25  # Fallback sea-distance multiplier when searoute cannot snap inland points


@dataclass(frozen=True)
class SeaRouteResult:
    distance_nm: float
    coordinates_latlon: list[list[float]]  # [[lat, lon], ...] ready for Leaflet
    route_type: str  # "searoute" | "direct_fallback"


def _point_line_distance(pt: list[float], start: list[float], end: list[float]) -> float:
    """Perpendicular distance in degrees for Douglas-Peucker simplification."""
    if start[0] == end[0] and start[1] == end[1]:
        return math.hypot(pt[0] - start[0], pt[1] - start[1])
    num = abs(
        (end[1] - start[1]) * pt[0]
        - (end[0] - start[0]) * pt[1]
        + end[0] * start[1]
        - end[1] * start[0]
    )
    den = math.hypot(end[1] - start[1], end[0] - start[0])
    return num / den if den > 0 else 0.0


def simplify_polyline(points: list[list[float]], tolerance: float = 0.05, max_points: int = 90) -> list[list[float]]:
    """Simplify a ``[[lat, lon], ...]`` polyline using Douglas-Peucker."""
    if len(points) <= 2:
        return points

    def _dp(pts: list[list[float]], eps: float) -> list[list[float]]:
        if len(pts) <= 2:
            return pts
        max_dist = 0.0
        max_idx = 0
        for i in range(1, len(pts) - 1):
            d = _point_line_distance(pts[i], pts[0], pts[-1])
            if d > max_dist:
                max_dist = d
                max_idx = i
        if max_dist > eps:
            left = _dp(pts[: max_idx + 1], eps)
            right = _dp(pts[max_idx:], eps)
            return left[:-1] + right
        return [pts[0], pts[-1]]

    simplified = _dp(points, tolerance)
    if len(simplified) > max_points:
        step = max(1, len(simplified) // max_points)
        reduced = simplified[::step]
        if reduced[-1] != simplified[-1]:
            reduced.append(simplified[-1])
        simplified = reduced

    return [[round(p[0], 4), round(p[1], 4)] for p in simplified]


def _wrap_lon(lon: float) -> float:
    """Normalize longitude into [-180.0, 180.0]."""
    wrapped = ((lon + 180.0) % 360.0) - 180.0
    if wrapped == -180.0 and lon > 0:
        return 180.0
    return wrapped


def _unwrap_near(lon: float, ref_lon: float) -> float:
    """Shift *lon* by a multiple of 360 so it is within 180 deg of *ref_lon*."""
    while lon - ref_lon > 180.0:
        lon -= 360.0
    while lon - ref_lon < -180.0:
        lon += 360.0
    return lon


def compute_sea_route(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    avoid: tuple[str, ...] = (),
) -> SeaRouteResult:
    """Compute maritime sea-lane distance (nm) and simplified Leaflet ``[[lat, lon], ...]`` polyline."""
    direct_km = haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    if direct_km < 2.0:
        return SeaRouteResult(
            distance_nm=round(direct_km / KM_PER_NM, 1),
            coordinates_latlon=[
                [round(origin_lat, 4), round(_wrap_lon(origin_lon), 4)],
                [round(dest_lat, 4), round(_wrap_lon(dest_lon), 4)],
            ],
            route_type="searoute",
        )

    try:
        import searoute as sr

        feature = sr.searoute(
            [origin_lon, origin_lat],
            [dest_lon, dest_lat],
            units="naut",
            restrictions=["northwest", *avoid],
        )
        props = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        raw_coords = geom.get("coordinates") or []
        length_nm = float(props.get("length") or 0.0)

        if raw_coords and length_nm > 0:
            # searoute may emit unwrapped continuous longitudes (>180 or <-180) across the Pacific.
            # Unwrap origin/dest to match searoute's continuous branch for distortion-free simplification,
            # then wrap all resulting longitudes back into [-180, 180] for Leaflet.
            first_lon = float(raw_coords[0][0])
            last_lon = float(raw_coords[-1][0])
            latlon_unwrapped = [[origin_lat, _unwrap_near(origin_lon, first_lon)]]
            for lon, lat in raw_coords:
                latlon_unwrapped.append([float(lat), float(lon)])
            latlon_unwrapped.append([dest_lat, _unwrap_near(dest_lon, last_lon)])

            simplified = simplify_polyline(latlon_unwrapped, tolerance=0.04, max_points=90)
            wrapped = [[round(lat, 4), round(_wrap_lon(lon), 4)] for lat, lon in simplified]
            return SeaRouteResult(
                distance_nm=round(length_nm, 1),
                coordinates_latlon=wrapped,
                route_type="searoute",
            )
    except Exception as exc:
        logger.debug("searoute failed for (%.3f,%.3f)->(%.3f,%.3f): %s", origin_lat, origin_lon, dest_lat, dest_lon, exc)

    fallback_nm = round((direct_km / KM_PER_NM) * DIRECT_ROUTING_FACTOR, 1)
    return SeaRouteResult(
        distance_nm=fallback_nm,
        coordinates_latlon=[
            [round(origin_lat, 4), round(_wrap_lon(origin_lon), 4)],
            [round(dest_lat, 4), round(_wrap_lon(dest_lon), 4)],
        ],
        route_type="direct_fallback",
    )
