"""Unit tests for hull-class DWT estimation, physical draft validation, and class-based cargo status."""

from app.services.ais_ingestion import sanitize_ais_draft
from app.services.vessel_state_classifier import determine_cargo_status
from app.utils.cargo import (
    classify_tanker_hull,
    estimate_dwt_from_dimensions,
    is_draft_physically_valid,
)


def test_estimate_dwt_from_dimensions_matches_standard_tanker_classes():
    # MR (~48K), LR1 (~75K), Aframax (~115-123K), Suezmax (~160K), VLCC (~300K)
    assert 44_000 <= estimate_dwt_from_dimensions(183, 32) <= 53_000
    assert 70_000 <= estimate_dwt_from_dimensions(228, 32) <= 82_000
    assert 105_000 <= estimate_dwt_from_dimensions(249, 44) <= 130_000
    assert 150_000 <= estimate_dwt_from_dimensions(274, 48) <= 170_000
    assert 285_000 <= estimate_dwt_from_dimensions(333, 60) <= 320_000

    # Swapped length/beam handled cleanly
    assert estimate_dwt_from_dimensions(60, 333) == estimate_dwt_from_dimensions(333, 60)

    # Corrupted 1.0m beam falls back to L/6 ratio
    fallback_dwt = estimate_dwt_from_dimensions(250, 1.0)
    assert fallback_dwt is not None and 100_000 <= fallback_dwt <= 135_000

    # Small harbor craft (<60m) returns None
    assert estimate_dwt_from_dimensions(42, 10) is None
    assert classify_tanker_hull(333, 60) == "VLCC"
    assert classify_tanker_hull(183, 32) == "MR"


def test_sanitize_ais_draft_rejects_vlcc_10x_glitches_and_sentinel():
    # Exact production glitches caught on 330m+ VLCCs
    assert sanitize_ais_draft(1.91, length_m=336.0) is None
    assert sanitize_ais_draft(2.01, length_m=333.0) is None
    assert sanitize_ais_draft(2.05, length_m=330.0) is None

    # ITU-R M.1371 25.5m sentinel always rejected
    assert sanitize_ais_draft(25.5, length_m=100.0) is None
    assert sanitize_ais_draft(25.5, length_m=330.0) is None
    assert sanitize_ais_draft(255, length_m=330.0) is None

    # Real drafts pass cleanly (both meters and decimeter integer format)
    assert sanitize_ais_draft(11.2, length_m=333.0) == 11.2
    assert sanitize_ais_draft(19.2, length_m=336.0) == 19.2
    assert sanitize_ais_draft(145, length_m=250.0) == 14.5
    assert is_draft_physically_valid(4.2, length_m=95.0) is True
    assert is_draft_physically_valid(12.5, length_m=95.0) is False


def test_determine_cargo_status_uses_hull_class_benchmarks_on_first_sighting():
    # VLCC with no historical min/max draft yet
    assert determine_cargo_status(19.5, None, None, None, length_m=333.0) == "laden"
    assert determine_cargo_status(11.2, None, None, None, length_m=333.0) == "ballast"
    # Neutral deadband (13.0..15.5m) stays unknown
    assert determine_cargo_status(14.2, None, None, None, length_m=333.0) == "unknown"

    # MR tanker
    assert determine_cargo_status(11.5, None, None, None, length_m=183.0) == "laden"
    assert determine_cargo_status(7.2, None, None, None, length_m=183.0) == "ballast"

    # Corrupted min_draft (2.05m on 330m VLCC) does not poison ratio -> falls back to hull class (10.8m = ballast)
    assert determine_cargo_status(10.8, 2.05, 10.8, None, length_m=330.0) == "ballast"
