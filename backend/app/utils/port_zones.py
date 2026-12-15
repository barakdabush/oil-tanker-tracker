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

from sqlalchemy import and_, func, not_, or_

from app.config import settings

# Type alias: (bbox=(min_lon, min_lat, max_lon, max_lat), polygons=[rings...])
ParsedZone = tuple[tuple[float, float, float, float], list[list[list[tuple[float, float]]]]]

# Minimum ocean-going commercial tanker length (meters) & DWT override.
# Harbor crew/supply launches, bilge/slop boats, and small bunker/river barges
# (<60m, without ocean DWT or swapped beam>=60m) are excluded across ingestion,
# API listings, detectors, and commercial oil-terminal berth/anchorage queues.
MIN_COMMERCIAL_TANKER_LENGTH_M = settings.MIN_TANKER_LENGTH_M
MIN_COMMERCIAL_TANKER_DWT = settings.MIN_TANKER_DWT

INLAND_BARGE_MAX_BEAM_M = settings.INLAND_BARGE_MAX_BEAM_M
INLAND_BARGE_MAX_LENGTH_M = settings.INLAND_BARGE_MAX_LENGTH_M
INLAND_BARGE_MAX_DWT = settings.INLAND_BARGE_MAX_DWT

# Numeric literals from settings (not user input), so the predicate needs no extra bind params.
_INLAND_BARGE_SQL = (
    f"(COALESCE(v.beam, 0) > 0 AND COALESCE(v.beam, 0) <= {float(INLAND_BARGE_MAX_BEAM_M)} "
    f"AND COALESCE(v.length, 0) > 0 AND COALESCE(v.length, 0) <= {float(INLAND_BARGE_MAX_LENGTH_M)} "
    f"AND COALESCE(v.dwt, 0) < {float(INLAND_BARGE_MAX_DWT)})"
)

COMMERCIAL_TANKER_SQL_PREDICATE = (
    "((v.length IS NULL OR v.length <= 0 "
    "OR v.length >= :min_tanker_length_m "
    "OR v.beam >= :min_tanker_length_m "
    "OR v.dwt >= :min_tanker_dwt) "
    f"AND NOT {_INLAND_BARGE_SQL})"
)


def is_small_barge_or_harbor_craft(
    length_m: Optional[float],
    dwt: Optional[float] = None,
    beam_m: Optional[float] = None,
) -> bool:
    """Return True if known vessel dimensions indicate a small barge/harbor craft.

    Never excludes vessels with missing/zero length, ocean-going DWT
    (>= MIN_COMMERCIAL_TANKER_DWT), or swapped AIS dimensions where beam >= threshold.
    """
    if dwt is not None and dwt >= MIN_COMMERCIAL_TANKER_DWT:
        return False
    if length_m is not None and length_m > 0:
        effective_length = (
            max(length_m, beam_m) if (beam_m is not None and beam_m > 0) else length_m
        )
        if effective_length < MIN_COMMERCIAL_TANKER_LENGTH_M:
            return True
    return False


def is_inland_tank_barge(
    length_m: Optional[float], beam_m: Optional[float], dwt: Optional[float] = None
) -> bool:
    """True when known dimensions match an inland tank barge (narrow, <=135 m, small DWT).

    Missing beam or length never matches, so vessels with incomplete static data are kept.
    """
    if not beam_m or beam_m <= 0 or not length_m or length_m <= 0:
        return False
    return (
        beam_m <= INLAND_BARGE_MAX_BEAM_M
        and length_m <= INLAND_BARGE_MAX_LENGTH_M
        and (dwt or 0.0) < INLAND_BARGE_MAX_DWT
    )


def commercial_tanker_filter(vessel_model: Any):
    """SQLAlchemy WHERE predicate excluding small harbor craft (<60m) and inland tank barges."""
    is_barge = and_(
        func.coalesce(vessel_model.beam, 0) > 0,
        func.coalesce(vessel_model.beam, 0) <= INLAND_BARGE_MAX_BEAM_M,
        func.coalesce(vessel_model.length, 0) > 0,
        func.coalesce(vessel_model.length, 0) <= INLAND_BARGE_MAX_LENGTH_M,
        func.coalesce(vessel_model.dwt, 0) < INLAND_BARGE_MAX_DWT,
    )
    return and_(
        or_(
            vessel_model.length.is_(None),
            vessel_model.length <= 0,
            vessel_model.length >= MIN_COMMERCIAL_TANKER_LENGTH_M,
            vessel_model.beam >= MIN_COMMERCIAL_TANKER_LENGTH_M,
            vessel_model.dwt >= MIN_COMMERCIAL_TANKER_DWT,
        ),
        not_(is_barge),
    )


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
            "(56.35 24.98, 56.72 24.98, 56.72 25.32, 56.35 25.32, 56.35 24.98)"
            "))"
        ),
    },
    # Khor al Fakkan: UAE Gulf of Oman terminal & northern bunkering anchorage (north of Fujairah 25.32N).
    "Khor al Fakkan": {
        "berth": (
            "MULTIPOLYGON(("
            "(56.34 25.33, 56.40 25.33, 56.40 25.41, 56.34 25.41, 56.34 25.33)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(56.37 25.32, 56.70 25.32, 56.70 25.56, 56.37 25.56, 56.37 25.32)"
            "))"
        ),
    },
    # Shinas: Oman Gulf of Oman waiting corridor between Sohar (24.64N) and Fujairah (24.98N).
    "Shinas": {
        "berth": (
            "MULTIPOLYGON(("
            "(56.44 24.71, 56.50 24.71, 56.50 24.78, 56.44 24.78, 56.44 24.71)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(56.46 24.64, 56.82 24.64, 56.82 24.98, 56.46 24.98, 56.46 24.64)"
            "))"
        ),
    },
    # Hamriyah: Sharjah oil/petrochemical free-zone port & offshore anchorage.
    "Hamriyah": {
        "berth": (
            "MULTIPOLYGON(("
            "(55.46 25.44, 55.52 25.44, 55.52 25.50, 55.46 25.50, 55.46 25.44)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(55.34 25.45, 55.52 25.45, 55.52 25.62, 55.34 25.62, 55.34 25.45)"
            "))"
        ),
    },
    # Port Khalid (Sharjah): Sharjah commercial oil & bunkering port + offshore anchorage.
    "Port Khalid (Sharjah)": {
        "berth": (
            "MULTIPOLYGON(("
            "(55.35 25.34, 55.40 25.34, 55.40 25.385, 55.35 25.385, 55.35 25.34)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(55.26 25.35, 55.365 25.35, 55.365 25.44, 55.26 25.44, 55.26 25.35)"
            "))"
        ),
    },
    # Port Rashid (Dubai): Dubai Maritime City / Drydocks / Port Rashid tanker berths & anchorage.
    "Port Rashid (Dubai)": {
        "berth": (
            "MULTIPOLYGON(("
            "(55.245 25.245, 55.305 25.245, 55.305 25.295, 55.245 25.295, 55.245 25.245)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(55.16 25.25, 55.26 25.25, 55.26 25.35, 55.16 25.35, 55.16 25.25)"
            "))"
        ),
    },
    # Ajman: UAE coastal port & bunkering berths between Sharjah and Hamriyah.
    "Ajman": {
        "berth": (
            "MULTIPOLYGON(("
            "(55.415 25.405, 55.455 25.405, 55.455 25.438, 55.415 25.438, 55.415 25.405)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(55.365 25.405, 55.425 25.405, 55.425 25.448, 55.365 25.448, 55.365 25.405)"
            "))"
        ),
    },
    # Mina Saqr (Ras Al Khaimah): Northern UAE Strait of Hormuz approach port & anchorage.
    "Mina Saqr (Ras Al Khaimah)": {
        "berth": (
            "MULTIPOLYGON(("
            "(56.02 25.955, 56.07 25.955, 56.07 25.995, 56.02 25.995, 56.02 25.955)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(55.93 25.94, 56.035 25.94, 56.035 26.05, 55.93 26.05, 55.93 25.94)"
            "))"
        ),
    },
    # Mina Zayed (Abu Dhabi): Abu Dhabi port & oil/bunker berths.
    "Mina Zayed (Abu Dhabi)": {
        "berth": (
            "MULTIPOLYGON(("
            "(54.34 24.50, 54.41 24.50, 54.41 24.55, 54.34 24.55, 54.34 24.50)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(54.22 24.50, 54.35 24.50, 54.35 24.64, 54.22 24.64, 54.22 24.50)"
            "))"
        ),
    },
    # Ruwais: ADNOC refining & petrochemical export complex.
    "Ruwais": {
        "berth": (
            "MULTIPOLYGON(("
            "(52.68 24.10, 52.78 24.10, 52.78 24.17, 52.68 24.17, 52.68 24.10)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(52.60 24.17, 52.84 24.17, 52.84 24.32, 52.60 24.32, 52.60 24.17)"
            "))"
        ),
    },
    # Das Island: Offshore UAE crude & LNG export terminal.
    "Das Island": {
        "berth": (
            "MULTIPOLYGON(("
            "(52.84 25.12, 52.92 25.12, 52.92 25.18, 52.84 25.18, 52.84 25.12)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(52.76 25.06, 52.98 25.06, 52.98 25.24, 52.76 25.24, 52.76 25.06)"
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
    # Amsterdam: Westpoort / Afrikahaven / Amerikahaven oil terminals & IJmuiden offshore anchorage.
    "Amsterdam": {
        "berth": (
            "MULTIPOLYGON(("
            "(4.56 52.38, 4.88 52.38, 4.88 52.48, 4.56 52.48, 4.56 52.38)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(4.18 52.42, 4.56 52.42, 4.56 52.62, 4.18 52.62, 4.18 52.42)"
            "))"
        ),
    },
    # Pengerang: Petronas RAPID / Vopak deepwater oil terminal & Singapore Eastern OPL anchorage.
    "Pengerang": {
        "berth": (
            "MULTIPOLYGON(("
            "(104.08 1.33, 104.22 1.33, 104.22 1.40, 104.08 1.40, 104.08 1.33)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(104.06 1.24, 104.48 1.24, 104.48 1.46, 104.06 1.46, 104.06 1.24)"
            "))"
        ),
    },
    # Istanbul / Marmara: Ambarli & Tuzla terminals + Bosporus South / Ahirkapi waiting anchorages.
    "Istanbul / Marmara": {
        "berth": (
            "MULTIPOLYGON("
            "((28.64 40.94, 28.86 40.94, 28.86 41.02, 28.64 41.02, 28.64 40.94)),"
            "((29.22 40.80, 29.34 40.80, 29.34 40.87, 29.22 40.87, 29.22 40.80))"
            ")"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(28.62 40.76, 29.32 40.76, 29.32 40.98, 28.62 40.98, 28.62 40.76)"
            "))"
        ),
    },
    # Mersin: Eastern Mediterranean oil & product terminal + offshore anchorage.
    "Mersin": {
        "berth": (
            "MULTIPOLYGON(("
            "(34.61 36.76, 34.72 36.76, 34.72 36.82, 34.61 36.82, 34.61 36.76)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(34.56 36.66, 34.78 36.66, 34.78 36.79, 34.56 36.79, 34.56 36.66)"
            "))"
        ),
    },
    # Cristobal: Panama Canal Atlantic-side oil/bunker berths & Limon Bay waiting anchorage.
    "Cristobal": {
        "berth": (
            "MULTIPOLYGON(("
            "(-79.94 9.31, -79.86 9.31, -79.86 9.39, -79.94 9.39, -79.94 9.31)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-80.02 9.34, -79.84 9.34, -79.84 9.52, -80.02 9.52, -80.02 9.34)"
            "))"
        ),
    },
    # Balboa: Panama Canal Pacific-side oil/bunker terminals (Melones/Rodman) & Taboguilla waiting anchorage.
    "Balboa": {
        "berth": (
            "MULTIPOLYGON(("
            "(-79.62 8.80, -79.52 8.80, -79.52 8.98, -79.62 8.98, -79.62 8.80)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-79.66 8.68, -79.38 8.68, -79.38 8.94, -79.66 8.94, -79.66 8.68)"
            "))"
        ),
    },
    # Hong Kong: Tsing Yi / Kwai Chung oil terminals & Lamma / Western tanker anchorages.
    "Hong Kong": {
        "berth": (
            "MULTIPOLYGON(("
            "(114.06 22.30, 114.16 22.30, 114.16 22.38, 114.06 22.38, 114.06 22.30)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(113.94 22.14, 114.22 22.14, 114.22 22.34, 113.94 22.34, 113.94 22.14)"
            "))"
        ),
    },
    # Le Havre: Le Havre & Antifer crude import terminals + Seine Bay offshore tanker anchorage.
    "Le Havre": {
        "berth": (
            "MULTIPOLYGON(("
            "(0.06 49.45, 0.24 49.45, 0.24 49.68, 0.06 49.68, 0.06 49.45)"
            "))"
        ),
        "anchorage": (
            "MULTIPOLYGON(("
            "(-0.22 49.42, 0.10 49.42, 0.10 49.65, -0.22 49.65, -0.22 49.42)"
            "))"
        ),
    },
}

# Reference parallel commercial tanker berth capacities (how many tankers can berth simultaneously).
# Used to seed `ports.max_parallel_berths` and compute live berth utilization % (full / high / normal / low).
PORT_MAX_PARALLEL_BERTHS: dict[str, int] = {
    # Middle East / Persian Gulf / Red Sea
    "Fujairah": 16,
    "Jebel Ali": 14,
    "Hamriyah": 6,
    "Port Khalid (Sharjah)": 6,
    "Port Rashid (Dubai)": 8,
    "Ajman": 4,
    "Mina Saqr (Ras Al Khaimah)": 6,
    "Mina Zayed (Abu Dhabi)": 8,
    "Ruwais": 10,
    "Das Island": 6,
    "Khor al Fakkan": 6,
    "Shinas": 4,
    "Sohar": 6,
    "Ras Tanura": 14,
    "Jubail": 12,
    "Yanbu": 10,
    "Jeddah": 10,
    "Kharg Island": 10,
    "Bandar Abbas": 10,
    "Basrah Oil Terminal": 6,
    "Mina Al Ahmadi": 10,
    "Ras Laffan": 14,
    "Mesaieed": 8,
    "Sitra": 6,
    "Suez": 10,
    "Ain Sokhna": 6,
    # Europe
    "Rotterdam": 45,
    "Antwerp": 26,
    "Amsterdam": 18,
    "Le Havre": 10,
    "Milford Haven": 8,
    "Immingham": 10,
    "Hamburg": 14,
    "Wilhelmshaven": 6,
    "Trieste": 6,
    "Augusta": 8,
    "Genoa": 8,
    "Marseille-Fos": 12,
    "Algeciras": 12,
    "Gibraltar": 8,
    "Piraeus": 10,
    "Istanbul / Marmara": 12,
    "Mersin": 8,
    "Ceyhan": 6,
    "Novorossiysk": 8,
    "Primorsk": 6,
    "Ust-Luga": 8,
    "Gdansk": 8,
    "Gothenburg": 8,
    # Asia
    "Singapore": 42,
    "Pengerang": 10,
    "Port Klang": 12,
    "Ningbo-Zhoushan": 24,
    "Qingdao": 16,
    "Dalian": 14,
    "Tianjin": 14,
    "Shanghai": 18,
    "Hong Kong": 14,
    "Ulsan": 18,
    "Yeosu": 14,
    "Chiba": 16,
    "Yokohama": 14,
    "Jamnagar": 12,
    "Sikka": 10,
    "Mumbai": 10,
    "Vadinar": 8,
    # Americas & Africa
    "Houston": 36,
    "Corpus Christi": 16,
    "Beaumont": 14,
    "LOOP": 6,
    "New Orleans": 18,
    "Galveston": 10,
    "Cristobal": 10,
    "Balboa": 10,
    "Santos": 12,
    "Bonny": 6,
    "Lagos": 8,
    "Durban": 8,
}

DEFAULT_MAX_PARALLEL_BERTHS = 8


def classify_berth_usage_level(utilization_pct: Optional[float]) -> Optional[str]:
    """Classify berth utilization % into full / high / normal / low."""
    if utilization_pct is None:
        return None
    if utilization_pct >= 85.0:
        return "full"
    if utilization_pct >= 60.0:
        return "high"
    if utilization_pct >= 25.0:
        return "normal"
    return "low"

