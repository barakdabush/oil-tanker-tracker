"""Every big oil terminal's berth/anchorage polygons fall inside an AIS subscription box."""

from app.services.ais_ingestion import AISSTREAM_BBOXES, TERMINAL_BBOXES, get_monitored_zones
from app.utils.port_zones import OIL_TERMINAL_ZONE_BOXES


def _covered(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> bool:
    return any(
        b_min_lat <= min_lat and max_lat <= b_max_lat and b_min_lon <= min_lon and max_lon <= b_max_lon
        for (b_min_lat, b_min_lon, b_max_lat, b_max_lon) in AISSTREAM_BBOXES
    )


def test_every_oil_terminal_zone_is_inside_a_subscribed_box():
    missing = [
        f"{name} {kind} {box}"
        for name, zones in OIL_TERMINAL_ZONE_BOXES.items()
        for kind, boxes in zones.items()
        for box in boxes
        if not _covered(*box)
    ]
    assert not missing, "outside AIS coverage: " + "; ".join(missing)


def test_terminal_boxes_are_valid_and_served_to_the_map():
    for min_lat, min_lon, max_lat, max_lon in TERMINAL_BBOXES:
        assert -90 <= min_lat < max_lat <= 90
        assert -180 <= min_lon < max_lon <= 180
        # Kept tight to limit non-tanker message volume.
        assert (max_lat - min_lat) * (max_lon - min_lon) <= 4.0
    kinds = [z["kind"] for z in get_monitored_zones()]
    assert kinds.count("terminal") == len(TERMINAL_BBOXES)
