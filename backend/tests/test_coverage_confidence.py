from app.services.coverage_confidence import CellStats, score_cell, transit_crosscheck


def test_empty_cell_never_busy_is_no_data():
    assert score_cell(CellStats(0, 0, None, 0)) == "no_data"


def test_empty_cell_normally_busy_is_gone_quiet():
    assert score_cell(CellStats(0, 0, None, 12)) == "gone_quiet"


def test_two_feeds_fresh_many_vessels_is_high():
    assert score_cell(CellStats(9, 2, 10.0, 20)) == "high"


def test_single_feed_few_vessels_is_low():
    assert score_cell(CellStats(2, 1, 20.0, 5)) == "low"


def test_stale_positions_are_low_even_with_two_feeds():
    assert score_cell(CellStats(9, 2, 300.0, 20)) == "low"


def test_single_feed_busy_fresh_is_medium():
    assert score_cell(CellStats(8, 1, 15.0, 20)) == "medium"


def test_crosscheck_flags_unverified_when_holes():
    r = transit_crosscheck(2, 3.7, gone_quiet_cells=6, active_cells=20)
    assert r["status"] == "both_low_unverified"


def test_crosscheck_consistent_low_when_coverage_intact():
    r = transit_crosscheck(2, 3.7, gone_quiet_cells=0, active_cells=20)
    assert r["status"] == "both_low_consistent"


def test_crosscheck_normal_traffic():
    assert transit_crosscheck(40, 90.0, 5, 20)["status"] == "consistent"


def test_crosscheck_without_reference():
    assert transit_crosscheck(3, None, 0, 0)["status"] == "no_reference"
