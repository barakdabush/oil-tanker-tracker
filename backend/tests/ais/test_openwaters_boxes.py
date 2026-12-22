from app.services.ais_ingestion import fit_openwaters_boxes, openwaters_connection_boxes
from app.services.openwaters_boxes import CHOKEPOINTS, TANKER_AREAS

PERSONAL_TOKEN_AREA = 400


def covered(boxes, lat: float, lon: float) -> bool:
    return any(b[0] <= lat <= b[2] and b[1] <= lon <= b[3] for b in boxes)


def area(boxes) -> float:
    return sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes)


def test_everything_fits_a_personal_token():
    boxes = fit_openwaters_boxes(PERSONAL_TOKEN_AREA)

    assert boxes[: len(CHOKEPOINTS)] == [list(b) for b in CHOKEPOINTS]
    assert all(covered(boxes, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in TANKER_AREAS)
    for lat, lon in ((51.93, 4.15), (51.3, 4.3), (29.7, -95.0), (37.2, 15.2), (35.55, 140.05)):
        assert covered(boxes, lat, lon)
    assert area(boxes) <= PERSONAL_TOKEN_AREA


def test_small_limit_keeps_the_chokepoints_first():
    boxes = fit_openwaters_boxes(100)

    assert list(CHOKEPOINTS[0]) in boxes
    assert area(boxes) <= 100


def test_two_connections_share_the_boxes():
    west = openwaters_connection_boxes(PERSONAL_TOKEN_AREA, east=False)
    east = openwaters_connection_boxes(PERSONAL_TOKEN_AREA, east=True)

    assert west and east
    assert sorted(west + east) == sorted(fit_openwaters_boxes(PERSONAL_TOKEN_AREA))
