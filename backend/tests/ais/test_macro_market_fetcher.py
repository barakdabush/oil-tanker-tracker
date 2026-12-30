"""Refining margin and hurricane risk from public daily figures."""

from app.services.macro_market_fetcher import compute_crack_spread_321, compute_gulf_hurricane_risk


def test_crack_spread_is_unknown_without_every_price():
    # ((2*2.50*42 + 1*2.80*42) / 3) - 80.0 = 109.20 - 80.0 = 29.20 $/bbl
    assert compute_crack_spread_321(rbob_gal=2.50, heating_oil_gal=2.80, wti_bbl=80.0) == 29.2
    assert compute_crack_spread_321(None, 2.80, 80.0) is None


def test_only_a_storm_near_the_gulf_counts_as_hurricane_risk():
    assert compute_gulf_hurricane_risk([]) == 0.0
    # Category 3 hurricane inside Gulf of Mexico
    gulf_score = compute_gulf_hurricane_risk([
        {"latitudeNumeric": 26.5, "longitudeNumeric": -90.2, "intensity": 105}
    ])
    assert gulf_score >= 70.0
    # Storm far away in Eastern Pacific should score 0
    assert compute_gulf_hurricane_risk([
        {"latitudeNumeric": 15.0, "longitudeNumeric": -130.0, "intensity": 120}
    ]) == 0.0
