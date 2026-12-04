"""Unit tests for PostGIS port berth/anchorage zone polygons and small-barge filtering."""

import re

from app.utils.port_zones import (
    MAJOR_PORT_ZONE_WKT,
    is_small_barge_or_harbor_craft,
    parse_geojson_zone,
    point_in_zone,
)


def _wkt_multipolygon_to_geojson(wkt: str) -> dict:
    """Minimal WKT MULTIPOLYGON -> GeoJSON converter for pure-Python test verification."""
    assert wkt.startswith("MULTIPOLYGON(") and wkt.endswith(")")
    body = wkt[len("MULTIPOLYGON(") : -1].strip()
    # Extract each ((x1 y1, x2 y2, ...)) polygon
    poly_matches = re.findall(r"\(\(([^()]+)\)\)", body)
    assert poly_matches, f"Failed to parse WKT: {wkt}"
    coords = []
    for ring_str in poly_matches:
        ring = []
        for pair in ring_str.split(","):
            lon_s, lat_s = pair.strip().split()
            ring.append([float(lon_s), float(lat_s)])
        coords.append([ring])
    return {"type": "MultiPolygon", "coordinates": coords}


def test_all_major_port_wkt_polygons_parse_and_are_closed():
    assert len(MAJOR_PORT_ZONE_WKT) >= 22
    for port_name, zones in MAJOR_PORT_ZONE_WKT.items():
        for zone_type in ("berth", "anchorage"):
            gj = _wkt_multipolygon_to_geojson(zones[zone_type])
            parsed = parse_geojson_zone(gj)
            assert parsed is not None, f"{port_name} {zone_type} failed to parse"
            _, polys = parsed
            for rings in polys:
                assert rings[0][0] == rings[0][-1], f"{port_name} {zone_type} ring is not closed"


def test_rotterdam_excludes_dordrecht_inland_river_barges():
    berth = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Rotterdam"]["berth"]))
    anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Rotterdam"]["anchorage"]))

    # Maasvlakte / Europoort oil terminal -> inside berth
    assert point_in_zone(4.06, 51.95, berth) is True
    # Maasvlakte offshore North Sea tanker anchorage -> inside anchorage
    assert point_in_zone(3.75, 52.05, anch) is True
    # Dordrecht / Papendrecht inland river barges (4.67E, 51.82N) -> outside BOTH!
    assert point_in_zone(4.67, 51.82, berth) is False
    assert point_in_zone(4.67, 51.82, anch) is False


def test_singapore_excludes_batam_coastal_barges():
    berth = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Singapore"]["berth"]))
    anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Singapore"]["anchorage"]))

    # Jurong Island / Pulau Bukom oil berths -> inside berth
    assert point_in_zone(103.72, 1.25, berth) is True
    # Singapore Eastern Petroleum Anchorage -> inside anchorage
    assert point_in_zone(103.92, 1.25, anch) is True
    # Batam / Sekupang Indonesian coastal barge parking (103.93E, 1.12N) -> outside BOTH!
    assert point_in_zone(103.93, 1.12, berth) is False
    assert point_in_zone(103.93, 1.12, anch) is False


def test_fujairah_and_sohar_berth_vs_anchorage():
    f_berth = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Fujairah"]["berth"]))
    f_anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Fujairah"]["anchorage"]))
    assert point_in_zone(56.37, 25.18, f_berth) is True
    assert point_in_zone(56.52, 25.15, f_anch) is True
    assert point_in_zone(56.68, 25.15, f_anch) is True  # widened east edge
    assert point_in_zone(56.52, 25.15, f_berth) is False

    s_berth = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Sohar"]["berth"]))
    s_anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Sohar"]["anchorage"]))
    assert point_in_zone(56.63, 24.50, s_berth) is True
    assert point_in_zone(56.75, 24.52, s_anch) is True
    assert point_in_zone(56.75, 24.52, s_berth) is False


def test_gulf_of_oman_new_ports_khor_al_fakkan_and_shinas():
    kf_berth = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Khor al Fakkan"]["berth"]))
    kf_anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Khor al Fakkan"]["anchorage"]))
    f_anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Fujairah"]["anchorage"]))

    # Khor al Fakkan terminal & northern waiting cluster (north of Fujairah 25.32N)
    assert point_in_zone(56.37, 25.36, kf_berth) is True
    assert point_in_zone(56.50, 25.42, kf_anch) is True
    assert point_in_zone(56.50, 25.42, f_anch) is False

    # Shinas corridor between Sohar (24.64N) and Fujairah (24.98N)
    sh_anch = parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT["Shinas"]["anchorage"]))
    assert point_in_zone(56.62, 24.80, sh_anch) is True
    assert point_in_zone(56.62, 24.80, f_anch) is False


def test_small_barge_and_harbor_craft_filter():
    from app.models import Vessel
    from app.utils.port_zones import commercial_tanker_filter

    # 21m Fujairah crew/supply launch (FOCAL STAR) -> excluded
    assert is_small_barge_or_harbor_craft(length_m=21.0, dwt=None, beam_m=6.0) is True
    # Small 35m harbor bunker boat with no DWT -> excluded
    assert is_small_barge_or_harbor_craft(length_m=35.0, dwt=None) is True
    # Small 45m barge with 1500 DWT -> excluded
    assert is_small_barge_or_harbor_craft(length_m=45.0, dwt=1500.0) is True
    # Just below 60m cutoff (59.9m harbor bunker barge) -> excluded
    assert is_small_barge_or_harbor_craft(length_m=59.9, dwt=996.0) is True
    # Exactly at 60m threshold -> kept
    assert is_small_barge_or_harbor_craft(length_m=60.0, dwt=1074.0) is False
    # Commercial 180m MR tanker with no DWT -> kept
    assert is_small_barge_or_harbor_craft(length_m=180.0, dwt=None) is False
    # Tanker with unknown or zero length & unknown DWT -> kept (never drop on missing metadata)
    assert is_small_barge_or_harbor_craft(length_m=None, dwt=None) is False
    assert is_small_barge_or_harbor_craft(length_m=0.0, dwt=None) is False
    # Commercial tanker with 50,000 DWT even if AIS length is missing/bad -> kept
    assert is_small_barge_or_harbor_craft(length_m=40.0, dwt=50000.0) is False
    # Swapped AIS dimensions (AL KHWAJA: length=16m, beam=63m) -> kept even without DWT
    assert is_small_barge_or_harbor_craft(length_m=16.0, dwt=None, beam_m=63.0) is False
    assert is_small_barge_or_harbor_craft(length_m=16.0, dwt=3020.0, beam_m=63.0) is False

    # Verify SQL predicate compiles cleanly and checks length, beam, and dwt
    sql_str = str(commercial_tanker_filter(Vessel))
    assert "vessels.length IS NULL" in sql_str
    assert "vessels.length >=" in sql_str
    assert "vessels.beam >=" in sql_str
    assert "vessels.dwt >=" in sql_str
