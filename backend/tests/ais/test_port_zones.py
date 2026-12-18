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


def _bbox(zone_wkt: str) -> tuple[float, float, float, float]:
    parsed = parse_geojson_zone(_wkt_multipolygon_to_geojson(zone_wkt))
    assert parsed is not None
    return parsed[0]


def _overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def test_oil_terminal_zones_do_not_overlap_other_ports():
    from app.utils.port_zones import OIL_TERMINAL_ZONE_BOXES

    assert len(OIL_TERMINAL_ZONE_BOXES) >= 40
    names = list(MAJOR_PORT_ZONE_WKT)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            if a not in OIL_TERMINAL_ZONE_BOXES and b not in OIL_TERMINAL_ZONE_BOXES:
                continue
            for za in ("berth", "anchorage"):
                for zb in ("berth", "anchorage"):
                    assert not _overlaps(
                        _bbox(MAJOR_PORT_ZONE_WKT[a][za]), _bbox(MAJOR_PORT_ZONE_WKT[b][zb])
                    ), f"{a} {za} overlaps {b} {zb}"


def test_ras_tanura_berth_leaves_juaymah_spms_to_juaymah():
    def zone(name, kind):
        return parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT[name][kind]))

    # Ju'aymah SPM field vs. Ras Tanura Sea Island
    assert point_in_zone(50.05, 26.90, zone("Ju'aymah", "berth"))
    assert not point_in_zone(50.05, 26.90, zone("Ras Tanura", "berth"))
    assert point_in_zone(50.17, 26.68, zone("Ras Tanura", "berth"))


def test_oil_terminal_zones_match_observed_tanker_positions():
    """Stationary tanker positions seen in our AIS feed land in the intended zone."""

    def zone(name, kind):
        return parse_geojson_zone(_wkt_multipolygon_to_geojson(MAJOR_PORT_ZONE_WKT[name][kind]))

    cases = [
        ("Milford Haven", "berth", -4.999, 51.699),  # Valero Pembroke jetty
        ("Milford Haven", "berth", -5.079, 51.698),
        ("Milford Haven", "anchorage", -5.342, 51.501),  # St Brides Bay
        ("Sines", "berth", -8.887, 37.951),
        ("Basra Oil Terminal", "berth", 48.757, 29.634),
        ("Basra Oil Terminal", "anchorage", 49.297, 29.312),
        ("Bandar Abbas", "anchorage", 56.403, 26.933),
        ("Ju'aymah", "anchorage", 50.215, 27.072),
    ]
    for name, kind, lon, lat in cases:
        assert point_in_zone(lon, lat, zone(name, kind)), f"{name} {kind} misses ({lat}, {lon})"


def test_boxes_to_multipolygon_wkt_rejects_degenerate_box():
    import pytest

    from app.utils.port_zones import boxes_to_multipolygon_wkt

    assert boxes_to_multipolygon_wkt([(1, 2, 3, 4)]).startswith("MULTIPOLYGON(((1.00 2.00")
    with pytest.raises(ValueError):
        boxes_to_multipolygon_wkt([(3, 2, 1, 4)])


def test_oil_terminal_boxes_within_a_zone_do_not_touch():
    """Boxes of one MULTIPOLYGON must not overlap or share an edge (PostGIS ST_IsValid)."""
    from app.utils.port_zones import OIL_TERMINAL_ZONE_BOXES

    for name, zones in OIL_TERMINAL_ZONE_BOXES.items():
        for kind, boxes in zones.items():
            for i, a in enumerate(boxes):
                for b in boxes[i + 1 :]:
                    touching = a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]
                    assert not touching, f"{name} {kind} boxes {a} and {b} touch"
