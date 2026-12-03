"""PostGIS berth & anchorage zone polygons for major global oil terminals.

Provides:
1. `MAJOR_PORT_ZONE_WKT`: verified WKT MultiPolygon definitions for the top oil
   terminals (berth/jetty zones vs. offshore commercial tanker anchorages),
   excluding inland river barge corridors (e.g. Dordrecht/Papendrecht near
   Rotterdam) and non-commercial coastal barge anchorages (e.g. Batam south of
   Singapore).
2. Fast pure-Python GeoJSON Polygon/MultiPolygon point-in-polygon matching with
   bounding-box pre-rejection so `VesselStateClassifier` can classify thousands
   of tankers in memory in milliseconds without per-vessel DB round-trips.
"""

from __future__ import annotations

import json
from typing import Any, Optional

# Type alias: (bbox=(min_lon, min_lat, max_lon, max_lat), polygons=[rings...])
ParsedZone = tuple[tuple[float, float, float, float], list[list[list[tuple[float, float]]]]]

# Minimum ocean-going commercial tanker length (meters).
# Harbor bunker boats / small river barges (<60m, without ocean DWT) are excluded
# from commercial oil-terminal berth and anchorage queues.
MIN_COMMERCIAL_TANKER_LENGTH_M = 60.0
MIN_COMMERCIAL_TANKER_DWT = 3000.0


def is_small_barge_or_harbor_craft(
    length_m: Optional[float],
    dwt: Optional[float] = None,
) -> bool:
    """Return True if known vessel dimensions indicate a small barge/harbor craft."""
    if dwt is not None and dwt >= MIN_COMMERCIAL_TANKER_DWT:
        return False
    if length_m is not None and 0 < length_m < MIN_COMMERCIAL_TANKER_LENGTH_M:
        return True
    return False


def _point_in_ring(lon: float, lat: float, ring: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test for a single closed linear ring."""
    n = len(ring)
    if n < 3:
        return False
    inside = False
    x1, y1 = ring[0]
    for i in range(1, n + 1):
        x2, y2 = ring[i % n]
        if ((y1 > lat) != (y2 > lat)) and (
            lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1
        ):
            inside = not inside
        x1, y1 = x2, y2
    return inside


def parse_geojson_zone(geojson_input: Any) -> Optional[ParsedZone]:
    """Parse a GeoJSON string or dict (Polygon or MultiPolygon) into a ParsedZone."""
    if not geojson_input:
        return None
    if isinstance(geojson_input, str):
        try:
            geom = json.loads(geojson_input)
        except (ValueError, TypeError):
            return None
    elif isinstance(geojson_input, dict):
        geom = geojson_input
    else:
        return None

    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return None

    raw_polygons = [coords] if gtype == "Polygon" else coords if gtype == "MultiPolygon" else []
    if not raw_polygons:
        return None

    polygons: list[list[list[tuple[float, float]]]] = []
    min_lon = float("inf")
    min_lat = float("inf")
    max_lon = float("-inf")
    max_lat = float("-inf")

    for poly in raw_polygons:
        parsed_rings: list[list[tuple[float, float]]] = []
        for ring in poly:
            pts = [(float(pt[0]), float(pt[1])) for pt in ring if len(pt) >= 2]
            if len(pts) < 3:
                continue
            for x, y in pts:
                if x < min_lon:
                    min_lon = x
                if x > max_lon:
                    max_lon = x
                if y < min_lat:
                    min_lat = y
                if y > max_lat:
                    max_lat = y
            parsed_rings.append(pts)
        if parsed_rings:
            polygons.append(parsed_rings)

    if not polygons:
        return None

    return (min_lon, min_lat, max_lon, max_lat), polygons


def point_in_zone(lon: float, lat: float, zone: Optional[ParsedZone]) -> bool:
    """Return True if (lon, lat) lies inside the ParsedZone (outer ring minus holes)."""
    if zone is None:
        return False
    (min_lon, min_lat, max_lon, max_lat), polygons = zone
    if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
        return False
    for rings in polygons:
        if not _point_in_ring(lon, lat, rings[0]):
            continue
        # Check interior holes (if any)
        in_hole = any(_point_in_ring(lon, lat, hole) for hole in rings[1:])
        if not in_hole:
            return True
    return False


# Verified WKT MultiPolygon definitions (lon lat) for the top global oil ports.
# Each entry maps Port.name -> {"berth": WKT, "anchorage": WKT}.
MAJOR_PORT_ZONE_WKT: dict[str, dict[str, str]] = {
    # Rotterdam: Europoort / Maasvlakte / Botlek / Pernis oil terminals (berth)
    # and Maasvlakte / North Sea offshore tanker anchorage (excludes Dordrecht/Papendrecht rivers).
    "Rotterdam": {
        "berth": (
            "MULTIPOLYGON(("
            "(3.96 51.90, 4.40 51.87, 4.40 51.93, 4.18 51.99, 3.96 51.98, 3.96 51.90)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(3.52 51.92, 3.98 51.92, 4.04 52.16, 3.52 52.16, 3.52 51.92)"
            "))"
        ),
    },
    # Singapore: Jurong Island / Pulau Bukom / Sebarok / Pasir Panjang oil berths
    # and Singapore Western & Eastern Petroleum Anchorages (excludes Batam/Sekupang south of 1.16N).
    "Singapore": {
        "berth": (
            "MULTIPOLYGON(("
            "(103.64 1.21, 103.85 1.21, 103.85 1.31, 103.64 1.31, 103.64 1.21)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON("
            "((103.58 1.16, 103.78 1.16, 103.78 1.24, 103.58 1.24, 103.58 1.16)),"
            "((103.83 1.20, 104.06 1.20, 104.06 1.33, 103.83 1.33, 103.83 1.20))"
            ")"
        ),
    },
    # Antwerp: Kanaaldok / Delwaidedok / North Oil & Chemical Terminals
    # and Western Scheldt / Flushing offshore waiting anchorages.
    "Antwerp": {
        "berth": (
            "MULTIPOLYGON(("
            "(4.20 51.24, 4.38 51.24, 4.38 51.38, 4.20 51.38, 4.20 51.24)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(3.45 51.34, 4.20 51.34, 4.20 51.49, 3.45 51.49, 3.45 51.34)"
            "))"
        ),
    },
    # Fujairah: FOIZ / VOPAK oil berths + offshore SPM buoys (berth)
    # and Fujairah Offshore Anchorage in the Gulf of Oman.
    "Fujairah": {
        "berth": (
            "MULTIPOLYGON(("
            "(56.34 25.13, 56.42 25.13, 56.42 25.23, 56.34 25.23, 56.34 25.13)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(56.35 24.98, 56.65 24.98, 56.65 25.32, 56.35 25.32, 56.35 24.98)"
            "))"
        ),
    },
    # Sohar: Sohar Industrial Port & Oil Jetties + Offshore Anchorage.
    "Sohar": {
        "berth": (
            "MULTIPOLYGON(("
            "(56.59 24.46, 56.68 24.46, 56.68 24.54, 56.59 24.54, 56.59 24.46)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(56.64 24.40, 56.90 24.40, 56.90 24.64, 56.64 24.64, 56.64 24.40)"
            "))"
        ),
    },
    # Algeciras: Algeciras / San Roque refinery piers + Bay of Algeciras / Gibraltar East Anchorage.
    "Algeciras": {
        "berth": (
            "MULTIPOLYGON(("
            "(-5.46 36.10, -5.36 36.10, -5.36 36.20, -5.46 36.20, -5.46 36.10)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-5.45 36.05, -5.25 36.05, -5.25 36.20, -5.45 36.20, -5.45 36.05)"
            "))"
        ),
    },
    # Houston: Houston Ship Channel / Baytown / Deer Park / Pasadena refineries
    # and Galveston Offshore Fairway Anchorage.
    "Houston": {
        "berth": (
            "MULTIPOLYGON(("
            "(-95.30 29.65, -94.94 29.65, -94.94 29.79, -95.30 29.79, -95.30 29.65)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-94.85 29.15, -94.52 29.15, -94.52 29.42, -94.85 29.42, -94.85 29.15)"
            "))"
        ),
    },
    # Port Arthur: Sabine-Neches / Port Arthur / Nederland crude terminals + Sabine Pass Offshore Anchorage.
    "Port Arthur": {
        "berth": (
            "MULTIPOLYGON(("
            "(-94.04 29.80, -93.84 29.80, -93.84 30.04, -94.04 30.04, -94.04 29.80)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-93.96 29.42, -93.62 29.42, -93.62 29.70, -93.96 29.70, -93.96 29.42)"
            "))"
        ),
    },
    # Corpus Christi: Inner Harbor & Ingleside crude export terminals + Port Aransas Offshore Anchorage.
    "Corpus Christi": {
        "berth": (
            "MULTIPOLYGON(("
            "(-97.52 27.79, -97.16 27.79, -97.16 27.86, -97.52 27.86, -97.52 27.79)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-97.08 27.66, -96.80 27.66, -96.80 27.88, -97.08 27.88, -97.08 27.66)"
            "))"
        ),
    },
    # Jebel Ali: Jebel Ali Port & Oil Terminal + Offshore Anchorage.
    "Jebel Ali": {
        "berth": (
            "MULTIPOLYGON(("
            "(55.01 24.97, 55.10 24.97, 55.10 25.05, 55.01 25.05, 55.01 24.97)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(54.90 25.02, 55.10 25.02, 55.10 25.20, 54.90 25.20, 54.90 25.02)"
            "))"
        ),
    },
    # Ras Tanura: North/South Piers, Sea Island & Ju'aymah SPM + Offshore Tanker Anchorage.
    "Ras Tanura": {
        "berth": (
            "MULTIPOLYGON(("
            "(50.00 26.61, 50.23 26.61, 50.23 26.97, 50.00 26.97, 50.00 26.61)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(50.14 26.52, 50.48 26.52, 50.48 27.04, 50.14 27.04, 50.14 26.52)"
            "))"
        ),
    },
}
