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
import re
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, Float, String, and_, column, func, not_, or_, table
from sqlalchemy.dialects import postgresql

from app.config import settings
from app.utils.cargo import DWT_SOURCE_SISTERS, own_dwt
from app.utils.mmsi_mid import MID_TO_ISO2, has_valid_imo, is_valid_imo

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
# Countries of the Rhine, Scheldt, Rhone and upper Danube, by the first three digits of an MMSI
_RIVER_COUNTRIES = ("NL", "BE", "DE", "CH", "LU", "FR", "AT", "HU", "SK", "CZ", "RS")
RIVER_MIDS = tuple(sorted(mid for mid, country in MID_TO_ISO2.items() if country in _RIVER_COUNTRIES))
_MMSI_AFTER_MID = 1_000_000
# Two letters and four digits, as OT5302. The sea-going ships of these countries have four letters, as PCSF
RIVER_CALLSIGN = "^[A-Z]{2}[0-9]{4}$"

# Stored with each oil-on-water snapshot. Raise it when a change of who is shown moves the lines of a chart,
# so that the chart can mark the day (app/services/method_changes.py)
# 2: river barges hidden by country and IMO number, not by width alone. 3: also by call sign, and 1 m more room
SHOWN_SHIPS_RULE = 3
BARGES_HIDDEN_SINCE_RULE = 2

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
    length_m: Optional[float],
    beam_m: Optional[float],
    dwt: Optional[float] = None,
    *,
    dwt_source: Optional[str],
    callsign: Optional[str],
    imo: Optional[int],
    mmsi: int,
) -> bool:
    """True for a ship from a country with rivers, without a valid IMO number, that has river size or a river call sign.

    A missing beam or length is not a river size, so vessels with incomplete static data are kept. A deadweight without a
    source, or borrowed from sister ships, is our own guess from the size, so it says nothing more about the ship.
    ``commercial_tanker_filter`` is the same rule in SQL.
    """
    has_river_size = 0 < (beam_m or 0) <= INLAND_BARGE_MAX_BEAM_M and 0 < (length_m or 0) <= INLAND_BARGE_MAX_LENGTH_M
    return (
        (has_river_size or re.match(RIVER_CALLSIGN, (callsign or "").strip()) is not None)
        and (own_dwt(dwt, dwt_source) or 0.0) < INLAND_BARGE_MAX_DWT
        and mmsi // _MMSI_AFTER_MID in RIVER_MIDS
        and not is_valid_imo(imo)
    )


def is_commercial_tanker(
    length_m: Optional[float],
    beam_m: Optional[float],
    dwt: Optional[float],
    *,
    dwt_source: Optional[str],
    callsign: Optional[str],
    imo: Optional[int],
    mmsi: int,
    is_other_ship: Optional[bool],
) -> bool:
    """The same rule as `commercial_tanker_filter`, for a ship that is already loaded."""
    return not is_other_ship and not is_small_barge_or_harbor_craft(length_m, dwt, beam_m) and not is_inland_tank_barge(
        length_m, beam_m, dwt, dwt_source=dwt_source, callsign=callsign, imo=imo, mmsi=mmsi
    )


def commercial_tanker_filter(vessel_model: Any):
    """SQLAlchemy WHERE predicate excluding small harbor craft (<60m), inland tank barges, and ships that a register
    calls something else than a tanker (`is_surely_no_tanker`)."""
    beam, length = func.coalesce(vessel_model.beam, 0), func.coalesce(vessel_model.length, 0)
    has_river_size = and_(
        beam > 0, beam <= INLAND_BARGE_MAX_BEAM_M, length > 0, length <= INLAND_BARGE_MAX_LENGTH_M
    )
    callsign = func.trim(func.coalesce(vessel_model.callsign, ""))
    is_barge = and_(
        or_(has_river_size, callsign.regexp_match(RIVER_CALLSIGN)),
        or_(
            vessel_model.dwt_source.is_(None),
            vessel_model.dwt_source == DWT_SOURCE_SISTERS,
            func.coalesce(vessel_model.dwt, 0) < INLAND_BARGE_MAX_DWT,
        ),
        or_(*(vessel_model.mmsi.between(mid * _MMSI_AFTER_MID, (mid + 1) * _MMSI_AFTER_MID - 1) for mid in RIVER_MIDS)),
        not_(has_valid_imo(vessel_model.imo)),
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
        vessel_model.is_other_ship.isnot(True),
    )


# The same filter for raw SQL that calls the vessels table ``v``. Only numbers from settings, so no bind parameters
COMMERCIAL_TANKER_SQL_PREDICATE = str(
    commercial_tanker_filter(
        table("v", column("length", Float), column("beam", Float), column("dwt", Float), column("dwt_source", String), column("callsign", String),
              column("imo", BigInteger), column("mmsi", BigInteger), column("is_other_ship", Boolean)).c
    ).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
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
    # Ras Tanura: North/South Piers & Sea Island (berth trimmed at 26.78N; Ju'aymah SPMs have their own zone) + offshore tanker anchorage.
    "Ras Tanura": {
        "berth": (
            "MULTIPOLYGON(("
            "(50.00 26.61, 50.23 26.61, 50.23 26.78, 50.00 26.78, 50.00 26.61)"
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


Box = tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)


def boxes_to_multipolygon_wkt(boxes: list[Box]) -> str:
    """WKT MULTIPOLYGON of one closed rectangle per (min_lon, min_lat, max_lon, max_lat) box."""
    polys = []
    for x0, y0, x1, y1 in boxes:
        if not (x0 < x1 and y0 < y1):
            raise ValueError(f"degenerate box {(x0, y0, x1, y1)}")
        polys.append(
            f"(({x0:.2f} {y0:.2f}, {x1:.2f} {y0:.2f}, {x1:.2f} {y1:.2f}, "
            f"{x0:.2f} {y1:.2f}, {x0:.2f} {y0:.2f}))"
        )
    return "MULTIPOLYGON(" + ",".join(polys) + ")"


# Berth/anchorage boxes for the big crude & product export/import terminals that had only the
# 5 km radius fallback. Drawn from terminal geography (jetties, SPM buoy fields, published
# anchorages) and, where our AIS feed sees traffic (Milford Haven, Sines, Ju'aymah, Basra,
# Bandar Abbas), checked against where stationary tankers actually sit. Berth boxes never
# overlap another port's berth box (the classifier gives an overlap to the lowest port id).
# Most of these terminals lie outside the aisstream subscription boxes in
# app/services/ais_ingestion.py, so their polygons only take effect once coverage reaches them.
OIL_TERMINAL_ZONE_BOXES: dict[str, dict[str, list[Box]]] = {
    # --- Middle East ---
    # Ju'aymah: Saudi Aramco offshore crude SPMs and LPG trestle north of Ras Tanura.
    "Ju'aymah": {"berth": [(49.95, 26.80, 50.12, 27.00)], "anchorage": [(49.98, 27.04, 50.40, 27.30)]},
    # Basra Oil Terminal (Mina al-Bakr), Khor al-Amaya and the SPMs; waiting area to the SE.
    "Basra Oil Terminal": {"berth": [(48.70, 29.55, 49.00, 29.82)], "anchorage": [(48.95, 29.20, 49.50, 29.55)]},
    # Kharg Island: T-jetty (east) and Sea Island (west); waiting tankers east of the island.
    "Kharg Island": {"berth": [(50.24, 29.18, 50.38, 29.30)], "anchorage": [(50.38, 29.10, 50.65, 29.40)]},
    # Mina Al Ahmadi: South/North piers and offshore SPMs; Kuwait outer anchorage.
    "Mina Al Ahmadi": {"berth": [(48.12, 29.02, 48.26, 29.12)], "anchorage": [(48.26, 28.95, 48.50, 29.20)]},
    # Bandar Abbas: Shahid Rajaee liquid-bulk jetties; tanker anchorage off Larak / Qeshm.
    "Bandar Abbas": {"berth": [(56.00, 27.06, 56.30, 27.20)], "anchorage": [(56.05, 26.80, 56.65, 27.06)]},
    # Muscat: Mina al Fahal crude SPMs (Oman Export Blend) and Port Sultan Qaboos.
    "Muscat": {"berth": [(58.47, 23.62, 58.60, 23.70)], "anchorage": [(58.45, 23.70, 58.70, 23.85)]},
    # Yanbu: commercial port (north) and Aramco crude / refinery terminals at King Fahd port.
    "Yanbu": {
        "berth": [(38.02, 24.05, 38.10, 24.12), (38.12, 23.88, 38.32, 24.02)],
        "anchorage": [(37.95, 23.78, 38.18, 23.95)],
    },
    # Ain Sukhna: SUMED pipeline southern terminal; Gulf of Suez waiting area.
    "Ain Sukhna": {"berth": [(32.30, 29.55, 32.42, 29.66)], "anchorage": [(32.42, 29.45, 32.58, 29.62)]},
    # Sidi Kerir: SUMED pipeline Mediterranean SPMs west of Alexandria.
    "Sidi Kerir": {"berth": [(29.60, 31.11, 29.76, 31.22)], "anchorage": [(29.55, 31.22, 29.80, 31.35)]},
    # --- Europe / Mediterranean / Black Sea / Baltic / Arctic ---
    # Milford Haven: Valero Pembroke, Puma and LNG jetties along the Haven; St Brides offshore anchorage.
    "Milford Haven": {"berth": [(-5.12, 51.68, -4.95, 51.72)], "anchorage": [(-5.45, 51.45, -5.15, 51.67)]},
    # Sines: Port of Sines liquid-bulk / petrochemical terminals; offshore anchorage to the west.
    "Sines": {"berth": [(-8.91, 37.925, -8.86, 37.965)], "anchorage": [(-9.05, 37.80, -8.92, 37.92)]},
    # Augusta: Priolo / Melilli / Augusta refinery jetties; outer roads east of the breakwater.
    "Augusta": {"berth": [(15.17, 37.12, 15.26, 37.26)], "anchorage": [(15.26, 37.10, 15.40, 37.28)]},
    # Trieste: SIOT (TAL pipeline) crude jetties in Muggia bay; Gulf of Trieste anchorage.
    "Trieste": {"berth": [(13.74, 45.59, 13.82, 45.66)], "anchorage": [(13.55, 45.62, 13.72, 45.72)]},
    # Skikda: Sonatrach oil & LNG port; outer roads.
    "Skikda": {"berth": [(6.88, 36.86, 6.98, 36.92)], "anchorage": [(6.85, 36.93, 7.08, 37.05)]},
    # Wilhelmshaven: NWO crude jetty and Jade terminals; Jade approach anchorage.
    "Wilhelmshaven": {"berth": [(8.10, 53.50, 8.20, 53.62)], "anchorage": [(7.80, 53.75, 8.15, 53.95)]},
    # Mongstad: Equinor refinery / crude terminal; Fensfjord approaches.
    "Mongstad": {"berth": [(4.97, 60.79, 5.06, 60.84)], "anchorage": [(4.75, 60.76, 4.96, 60.86)]},
    # Sullom Voe: Shetland crude terminal jetties; Yell Sound anchorage.
    "Sullom Voe": {"berth": [(-1.33, 60.43, -1.24, 60.50)], "anchorage": [(-1.35, 60.51, -1.15, 60.62)]},
    # Novorossiysk: Sheskharis oil harbour (Tsemes Bay) and CPC SPMs at Yuzhnaya Ozereyevka.
    "Novorossiysk": {
        "berth": [(37.76, 44.66, 37.83, 44.73), (37.58, 44.62, 37.70, 44.70)],
        "anchorage": [(37.72, 44.52, 37.98, 44.65)],
    },
    # Primorsk: Baltic Pipeline System crude & product berths; Gulf of Finland anchorage.
    "Primorsk": {"berth": [(28.60, 60.31, 28.76, 60.37)], "anchorage": [(28.45, 60.20, 28.75, 60.30)]},
    # Ust-Luga: Luga Bay oil & product terminals; Narva/Luga Bay anchorage.
    "Ust-Luga": {"berth": [(28.33, 59.64, 28.46, 59.72)], "anchorage": [(28.05, 59.62, 28.32, 59.80)]},
    # Murmansk: Kola Bay oil transshipment; outer Kola Bay waiting area.
    "Murmansk": {"berth": [(33.00, 68.93, 33.12, 69.10)], "anchorage": [(33.15, 69.10, 33.45, 69.25)]},
    # Aktau: Caspian crude & product berths.
    "Aktau": {"berth": [(51.12, 43.58, 51.22, 43.67)], "anchorage": [(51.00, 43.55, 51.11, 43.68)]},
    # --- Asia ---
    # Ningbo-Zhoushan: Zhenhai / Beilun / Daxie crude berths and Zhoushan (Aoshan, Cezi, Mamu)
    # storage terminals; Xiazhimen outer anchorage.
    "Ningbo-Zhoushan": {
        "berth": [(121.55, 29.85, 121.98, 30.02), (121.99, 29.85, 122.35, 30.30)],
        "anchorage": [(122.35, 29.70, 122.70, 30.10)],
    },
    # Qingdao: Huangdao oil port and Dongjiakou crude terminal; Jiaozhou Bay outer anchorage.
    "Qingdao": {
        "berth": [(120.18, 35.98, 120.34, 36.10), (119.75, 35.55, 119.90, 35.65)],
        "anchorage": [(120.25, 35.85, 120.50, 35.97)],
    },
    # Dalian: main harbour and Xingang (Dagushan) crude terminal; outer anchorage.
    "Dalian": {
        "berth": [(121.60, 38.90, 121.72, 38.96), (121.80, 38.97, 121.92, 39.03)],
        "anchorage": [(121.70, 38.80, 121.95, 38.89)],
    },
    # Ulsan: SK / S-Oil refinery jetties and offshore SPMs; outer anchorage.
    "Ulsan": {"berth": [(129.33, 35.40, 129.46, 35.54)], "anchorage": [(129.46, 35.35, 129.60, 35.55)]},
    # Yeosu: GS Caltex refinery jetties in Gwangyang Bay; southern anchorage.
    "Yeosu": {"berth": [(127.60, 34.72, 127.80, 34.88)], "anchorage": [(127.70, 34.55, 127.90, 34.71)]},
    # Chiba: east Tokyo Bay refineries (Chiba, Sodegaura, Ichihara); bay-centre waiting area.
    "Chiba": {"berth": [(139.95, 35.40, 140.12, 35.62)], "anchorage": [(139.85, 35.45, 139.94, 35.60)]},
    # Yokohama: Negishi refinery, Yokohama and Kawasaki oil berths; Yokohama anchorage.
    "Yokohama": {"berth": [(139.60, 35.38, 139.75, 35.52)], "anchorage": [(139.70, 35.30, 139.82, 35.37)]},
    # Kozmino: ESPO crude terminal; Nakhodka Gulf anchorage.
    "Kozmino": {"berth": [(133.03, 42.69, 133.14, 42.75)], "anchorage": [(133.00, 42.60, 133.20, 42.68)]},
    # Vadinar: Nayara / IOCL SPMs and Sikka (Jamnagar) SPMs in the Gulf of Kutch.
    "Vadinar": {"berth": [(69.60, 22.42, 69.92, 22.60)], "anchorage": [(69.40, 22.50, 69.59, 22.70)]},
    # Mumbai (JNPT): JNPT liquid berths, Jawahar Dweep (Butcher Island) and Pir Pau piers.
    "Mumbai (JNPT)": {"berth": [(72.84, 18.88, 72.98, 19.02)], "anchorage": [(72.70, 18.80, 72.83, 19.00)]},
    # Paradip: oil jetties and IOCL SPM offshore; outer anchorage.
    "Paradip": {"berth": [(86.60, 20.20, 86.85, 20.32)], "anchorage": [(86.70, 20.05, 86.95, 20.19)]},
    # --- Africa ---
    # Bonny: Bonny River terminal and Bonny offshore SPMs; fairway anchorage.
    "Bonny": {
        "berth": [(7.10, 4.38, 7.22, 4.48), (7.00, 4.10, 7.25, 4.28)],
        "anchorage": [(6.85, 4.05, 6.99, 4.30)],
    },
    # Escravos: Chevron offshore crude loading; western waiting area.
    "Escravos": {"berth": [(4.95, 5.45, 5.20, 5.65)], "anchorage": [(4.80, 5.40, 4.94, 5.65)]},
    # Forcados: offshore crude SPMs.
    "Forcados": {"berth": [(5.20, 5.20, 5.42, 5.40)], "anchorage": [(5.05, 5.15, 5.19, 5.40)]},
    # Luanda: port oil berths; outer roads (most Angolan crude loads from offshore FPSOs).
    "Luanda": {"berth": [(13.20, -8.83, 13.27, -8.75)], "anchorage": [(13.10, -8.80, 13.19, -8.68)]},
    # --- Americas ---
    # Louisiana Offshore Oil Port: deepwater SPMs; safety-fairway anchorage to the west.
    "Louisiana Offshore Oil Port": {"berth": [(-90.08, 28.84, -89.97, 28.93)], "anchorage": [(-90.20, 28.75, -90.09, 28.95)]},
    # Long Beach: Long Beach / Los Angeles liquid-bulk berths; San Pedro Bay anchorages.
    "Long Beach": {"berth": [(-118.28, 33.72, -118.14, 33.78)], "anchorage": [(-118.25, 33.62, -118.05, 33.71)]},
    # Valdez: Alyeska Marine Terminal (TAPS); Valdez Arm waiting area.
    "Valdez": {"berth": [(-146.42, 61.07, -146.32, 61.12)], "anchorage": [(-146.75, 60.95, -146.55, 61.08)]},
    # Cayo Arcas: Pemex offshore crude SPMs and FSO.
    "Cayo Arcas": {"berth": [(-92.08, 20.12, -91.90, 20.30)], "anchorage": [(-92.25, 20.10, -92.09, 20.35)]},
    # Jose: PDVSA José terminal SPMs; offshore waiting area.
    "Jose": {"berth": [(-64.98, 10.08, -64.82, 10.20)], "anchorage": [(-64.98, 10.21, -64.78, 10.35)]},
    # Maracaibo: Lake Maracaibo strait terminals (Bajo Grande, La Salina); outer-bar anchorage.
    "Maracaibo": {"berth": [(-71.70, 10.40, -71.40, 10.75)], "anchorage": [(-71.70, 10.95, -71.45, 11.15)]},
    # Angra dos Reis: TEBIG (Ilha Grande) crude terminal; Ilha Grande bay anchorage.
    "Angra dos Reis": {"berth": [(-44.30, -23.10, -44.18, -22.98)], "anchorage": [(-44.40, -23.15, -44.31, -23.00)]},
    # São Sebastião: TEBAR in the São Sebastião channel; northern channel-entrance anchorage.
    "São Sebastião": {"berth": [(-45.43, -23.85, -45.36, -23.75)], "anchorage": [(-45.42, -23.74, -45.30, -23.62)]},
}

MAJOR_PORT_ZONE_WKT.update(
    {
        name: {zone: boxes_to_multipolygon_wkt(boxes) for zone, boxes in zones.items()}
        for name, zones in OIL_TERMINAL_ZONE_BOXES.items()
    }
)


def port_zone_boxes(margin_deg: float) -> list[tuple[float, float, float, float]]:
    """(min_lat, min_lon, max_lat, max_lon) around each port's berth and anchorage zones."""
    boxes = []
    for zones in MAJOR_PORT_ZONE_WKT.values():
        points = [
            (float(lon), float(lat))
            for wkt in zones.values()
            if wkt
            for lon, lat in re.findall(r"(-?[\d.]+) (-?[\d.]+)", wkt)
        ]
        lons, lats = zip(*points)
        boxes.append(
            (min(lats) - margin_deg, min(lons) - margin_deg, max(lats) + margin_deg, max(lons) + margin_deg)
        )
    return boxes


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

