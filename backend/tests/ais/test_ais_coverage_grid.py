"""Empirical AIS coverage grid and the dark vs out-of-coverage verdict."""

import math

from app.services.vessel_state_classifier import classify_vessel_state_with_reason
from app.utils.ais_coverage_grid import (
    CoverageGrid,
    cell_of,
    classify_silence,
    destination,
    projected_path,
)
from app.utils.geo import haversine_km

# Covered: a 3x3 block of cells around Rotterdam (51-53N, 3-5E).
GRID = CoverageGrid(frozenset((lat, lon) for lat in (51, 52, 53) for lon in (3, 4, 5)))


def test_cell_of_floors_and_wraps_longitude():
    assert cell_of(51.9, 4.1) == (51, 4)
    assert cell_of(-0.5, -0.5) == (-1, -1)
    assert cell_of(10.0, 180.5) == (10, -180)


def test_destination_matches_distance_and_bearing():
    lat, lon = destination(52.0, 4.0, 90.0, 100.0)
    assert math.isclose(haversine_km(52.0, 4.0, lat, lon), 100.0, rel_tol=1e-3)
    assert lon > 4.0 and abs(lat - 52.0) < 0.1


def test_projected_path_is_capped_and_stepped():
    pts = projected_path(52.0, 4.0, 10.0, 0.0, hours=100)  # capped at 48 h -> 888.96 km
    assert math.isclose(haversine_km(52.0, 4.0, *pts[-1]), 10 * 1.852 * 48, rel_tol=1e-3)
    assert len(pts) == math.ceil(10 * 1.852 * 48 / 25.0)
    assert projected_path(52.0, 4.0, 0.0, 0.0, hours=5) == []


def test_from_cells_uses_active_hour_share():
    g = CoverageGrid.from_cells([(1, 1, 84), (2, 2, 83), (3, 3, 168)], window_hours=168, min_active_share=0.5)
    assert g.covered == frozenset({(1, 1), (3, 3)})


def test_last_position_outside_coverage_is_out_of_coverage():
    assert classify_silence(GRID, 40.0, -30.0, 12.0, 90.0, 8) == ("out_of_coverage", "last_position_uncovered")


def test_ship_sailing_out_of_coverage_is_out_of_coverage():
    # Heading west at 12 kn from 52N 4E: leaves the 3-5E block within 8 h.
    assert classify_silence(GRID, 52.0, 4.0, 12.0, 270.0, 8) == ("out_of_coverage", "sailed_out_of_coverage")


def test_ship_whose_track_stays_in_coverage_is_dark():
    # 4 kn north for 6 h = 44 km, still inside 51-54N.
    assert classify_silence(GRID, 52.0, 4.5, 4.0, 0.0, 6) == ("dark", "silent_inside_coverage")


def test_stationary_ship_inside_coverage_is_dark():
    assert classify_silence(GRID, 52.0, 4.0, 0.2, None, 30) == ("dark", "silent_while_stationary")


def test_without_a_grid_every_silence_stays_dark():
    empty = CoverageGrid(frozenset())
    assert classify_silence(empty, 40.0, -30.0, 12.0, 90.0, 8) == ("dark", "coverage_unknown")
    assert classify_silence(GRID, None, None, None, None, 8) == ("dark", "coverage_unknown")


def _classify(**kw):
    base = dict(
        age_hours=10.0, speed=12.0, nav_status=None, cargo_status="laden", is_dark=False,
        in_active_sts=False, nearest_port_id=None, nearest_port_dist_km=None,
    )
    base.update(kw)
    return classify_vessel_state_with_reason(**base)


def test_classifier_marks_stale_out_of_coverage_ships_out_of_range():
    assert _classify(out_of_coverage=True) == ("out_of_range", None, "out_of_coverage")
    assert _classify() == ("dark", None, "ais_stale_over_6h")
    # An open dark gap wins; a fresh position wins over an old out-of-coverage gap.
    assert _classify(is_dark=True, out_of_coverage=True)[0] == "dark"
    assert _classify(age_hours=1.0, out_of_coverage=True)[0] != "out_of_range"
