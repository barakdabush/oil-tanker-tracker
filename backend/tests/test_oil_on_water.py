"""Global oil-on-water estimator (app/utils/oil_on_water.py)."""

import math
from dataclasses import replace

import pytest

from app.utils.cargo import estimate_laden_barrels_from_dwt
from app.utils.oil_on_water import (
    LADEN_FILL,
    FleetVessel,
    estimate_oil_on_water,
    laden_share_by_class,
    observation_of,
    ship_cargo,
)

VLCC = dict(length_m=330.0, beam_m=60.0, dwt=300_000.0)
CAP = estimate_laden_barrels_from_dwt(300_000.0)


def vessel(mmsi=1, *, draft=None, status=None, age=1.0, gap=None, eta=None, state="in_transit_laden", **dims):
    d = dict(VLCC)
    d.update(dims)
    return FleetVessel(
        mmsi=mmsi, draft_m=draft, own_empty_draft=None, own_full_draft=None, cargo_status=status,
        operational_state=state, age_hours=age, gap_status=gap, eta_hours_ahead=eta, **d,
    )


@pytest.mark.parametrize(
    "age, gap, eta, expected",
    [
        (1.0, None, None, "live"),
        (10.0, None, None, "out_of_range"),
        (10.0, "out_of_coverage", None, "out_of_range"),
        (10.0, "dark", None, "dark"),
        (40 * 24.0, None, None, "expired"),                 # silent > 30 days, no ETA
        (40 * 24.0, None, 5 * 24.0, "out_of_range"),        # ETA still ahead: keep carrying
        (10 * 24.0, None, -5 * 24.0, "expired"),            # its ETA passed days ago
        (10 * 24.0, None, -24.0, "out_of_range"),           # within the 48 h ETA grace
    ],
)
def test_observation(age, gap, eta, expected):
    assert observation_of(vessel(age=age, gap=gap, eta=eta)) == expected


def test_ballast_ships_carry_nothing():
    sc = ship_cargo(vessel(draft=10.5, status="ballast"), {"*": 0.5})
    assert sc.barrels == 0 and sc.sigma == 0 and sc.basis == "ballast"


def test_laden_ship_uses_draft_and_full_load_without_draft():
    full = ship_cargo(vessel(draft=22.5, status="laden"), {"*": 0.5})
    assert full.basis == "class_drafts" and math.isclose(full.barrels, CAP, rel_tol=1e-6)
    no_draft = ship_cargo(vessel(draft=None, status="laden"), {"*": 0.5})
    assert no_draft.basis == "full_load" and no_draft.barrels == CAP


def test_unknown_without_draft_uses_class_laden_share():
    sc = ship_cargo(vessel(status="unknown"), {"*": 0.5, "VLCC": 0.3})
    assert sc.basis == "prior"
    assert math.isclose(sc.barrels, 0.3 * LADEN_FILL * CAP)
    assert math.isclose(sc.sigma, LADEN_FILL * CAP * math.sqrt(0.3 * 0.7))


def test_small_craft_and_unsized_ships_are_skipped():
    assert ship_cargo(vessel(length_m=80.0, beam_m=14.0, dwt=3000.0), {"*": 0.5}) is None
    assert ship_cargo(vessel(length_m=None, beam_m=None, dwt=None), {"*": 0.5}) is None


def test_laden_share_needs_enough_live_ships():
    few = [vessel(i, status="laden") for i in range(10)]
    assert laden_share_by_class(few)["VLCC"] == 0.5  # falls back to the default
    many = [vessel(i, status="laden") for i in range(12)] + [vessel(100 + i, status="ballast") for i in range(28)]
    assert math.isclose(laden_share_by_class(many)["VLCC"], 12 / 40)
    stale = [vessel(i, status="laden", age=10.0) for i in range(40)]
    assert laden_share_by_class(stale)["*"] == 0.5  # only live ships set the share


def test_totals_range_and_buckets():
    fleet = (
        [vessel(i, draft=22.5, status="laden") for i in range(40)]
        + [vessel(100 + i, draft=10.0, status="ballast") for i in range(40)]
        + [vessel(200 + i, draft=22.5, status="laden", age=20.0, gap="out_of_coverage") for i in range(10)]
        + [vessel(300 + i, status="laden", age=50 * 24.0) for i in range(5)]  # expired
    )
    est = estimate_oil_on_water(fleet)
    assert est.ships_counted == 90 and est.ships_live == 80 and est.ships_carried == 10
    assert est.ships_expired == 5
    assert math.isclose(est.total_bbl, 50 * CAP, rel_tol=1e-6)
    assert est.by_group["out_of_range"]["bbl"] == pytest.approx(10 * CAP)
    assert est.by_basis["ballast"]["ships"] == 40
    # Systematic: 20% of carried barrels (no prior ships here).
    assert est.systematic_bbl == pytest.approx(0.2 * 10 * CAP)
    assert est.low_bbl < est.total_bbl < est.high_bbl
    assert est.high_bbl - est.total_bbl == pytest.approx(2 * est.random_sigma_bbl + est.systematic_bbl)
    # 5 expired VLCCs extrapolated at the average counted VLCC (50 laden of 90 counted).
    assert est.untracked_extrapolated_bbl == pytest.approx(5 * 50 * CAP / 90)
    d = est.as_dict()
    assert d["total_bbl"] == round(50 * CAP) and "by_group" in d and "laden_share_by_class" in d


def test_random_error_shrinks_relative_to_total_as_fleet_grows():
    small = estimate_oil_on_water([vessel(i, draft=22.5, status="laden") for i in range(10)])
    big = estimate_oil_on_water([vessel(i, draft=22.5, status="laden") for i in range(1000)])
    assert big.random_sigma_bbl / big.total_bbl < small.random_sigma_bbl / small.total_bbl / 5


def test_by_class_breakdown_adds_up_to_total():
    fleet = [vessel(1, draft=22.5, status="laden"), vessel(2, draft=12.0, status="laden", length_m=183.0, beam_m=32.0, dwt=50_000.0)]
    est = estimate_oil_on_water(fleet)
    d = est.as_dict()
    assert set(d["by_class"]) == {"VLCC", "MR"}
    assert sum(b["bbl"] for b in d["by_class"].values()) == pytest.approx(d["total_bbl"], abs=2)


def test_a_ship_with_two_records_counts_once_under_the_one_heard_last():
    new = vessel(2, draft=22.5, status="laden")
    old = replace(vessel(1, draft=22.5, status="laden", age=100.0), superseded=True)
    long_gone = replace(vessel(3, status="laden", age=40 * 24.0), superseded=True)
    alone, both = estimate_oil_on_water([new]), estimate_oil_on_water([old, new, long_gone])
    assert (both.total_bbl, both.ships_counted, both.ships_expired) == (alone.total_bbl, 1, 0)
    assert (both.ships_superseded, both.superseded_bbl) == (1, pytest.approx(CAP))
