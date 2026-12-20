"""Barrels moved per day (app/utils/oil_flow.py)."""

import math
from datetime import date, timedelta

import pytest

from app.utils import oil_flow as F
from app.utils.cargo import estimate_laden_barrels_from_dwt

VLCC = F.ShipSpec(1, 330.0, 60.0, 300_000.0, None, None)  # class drafts 10.0 .. 21.5 m
CAP = estimate_laden_barrels_from_dwt(300_000.0)
END = date(2026, 12, 19)
START = END - timedelta(days=F.WINDOW_DAYS - 1)


def days(n, start=START):
    return [start + timedelta(days=i) for i in range(n)]


def cycle_series(start, period, laden_days, *, laden=21.5, ballast=10.0, n=F.WINDOW_DAYS):
    """Daily drafts for a ship that loads every ``period`` days and stays laden ``laden_days``."""
    return [(d, laden if (i % period) < laden_days else ballast) for i, d in enumerate(days(n, start))]


def ship(mmsi):
    return F.ShipSpec(mmsi, 330.0, 60.0, 300_000.0, None, None)


def test_steps_detect_load_and_discharge_with_full_cargo():
    series = [(START, 10.0), (START + timedelta(days=1), 21.5), (START + timedelta(days=9), 10.0)]
    steps = F.detect_steps(VLCC, series)
    assert [s.kind for s in steps] == ["load", "discharge"]
    assert all(math.isclose(s.barrels, CAP, rel_tol=1e-6) for s in steps)
    assert steps[0].gap_days == 1 and steps[1].gap_days == 8


def test_small_changes_are_not_steps():
    # 0.8 m is under the draft threshold; 1.5 m is about 13% of capacity, under the fill threshold
    series = [(START, 15.0), (START + timedelta(days=1), 15.8), (START + timedelta(days=2), 17.3)]
    assert F.detect_steps(VLCC, series) == []


def test_invalid_drafts_are_dropped():
    series = F.clean_series(VLCC, [(START, 10.0), (START + timedelta(days=1), 99.0), (START + timedelta(days=2), None)])
    assert series == [(START, 10.0)]


def test_barrel_days_carries_short_gaps_only():
    # laden on day 0, then silent: days 0..3 are carried (gap <= 3), later days are not
    bd, observed = F.barrel_days(VLCC, [(START, 21.5)], START, START + timedelta(days=9))
    assert observed == 1
    assert math.isclose(bd, 4 * CAP, rel_tol=1e-6)


def test_turnover_recovers_known_cycle():
    # every ship loads once per 20-day cycle and is laden 10 of those days:
    # loads per day / barrels aboard = (CAP/20) / (CAP*10/20) = 1/10
    fleet = [(ship(m), cycle_series(START - timedelta(days=m % 20), 20, 10, n=F.WINDOW_DAYS + 20)) for m in range(40)]
    est = F.estimate_flow(fleet, window_end=END, series_start=START, stock_bbl=1e9, stock_low_bbl=8e8, stock_high_bbl=1.2e9)
    t = est.turnover
    assert t.ships == 40
    assert t.per_day == pytest.approx(0.1, rel=0.15)
    assert t.days_aboard == pytest.approx(10, rel=0.15)
    assert t.low <= t.per_day <= t.high
    assert est.flow_bbl_d == pytest.approx(t.per_day * 1e9)
    assert est.flow_low_bbl_d <= est.flow_bbl_d <= est.flow_high_bbl_d


def test_rarely_heard_ships_do_not_set_turnover():
    # heard only on the day it loads and the day after: its loads would inflate turnover
    sparse = [(ship(m), [(START + timedelta(days=5), 10.0), (START + timedelta(days=6), 21.5)]) for m in range(50)]
    est = F.estimate_flow(sparse, window_end=END, series_start=START, stock_bbl=1e9)
    assert est.turnover.ships == 0
    assert est.turnover.per_day is None and est.flow_bbl_d is None
    # ... but their loads still show in the observed daily series
    day6 = next(d for d in est.days if d.day == START + timedelta(days=6))
    assert day6.loads == 50 and math.isclose(day6.loads_bbl, 50 * CAP, rel_tol=1e-6)


def test_too_few_well_observed_ships_publishes_no_flow():
    fleet = [(ship(m), cycle_series(START, 20, 10)) for m in range(F.MIN_WELL_OBSERVED_SHIPS - 1)]
    est = F.estimate_flow(fleet, window_end=END, series_start=START, stock_bbl=1e9)
    assert est.turnover.ships == F.MIN_WELL_OBSERVED_SHIPS - 1
    assert est.flow_bbl_d is None


def test_steps_after_long_silence_are_left_out_of_daily_series():
    series = [(START, 10.0), (START + timedelta(days=10), 21.5)]  # loaded somewhere unheard
    est = F.estimate_flow([(VLCC, series)], window_end=END, series_start=START)
    assert sum(d.loads for d in est.days) == 0


def test_as_dict_shape():
    fleet = [(ship(m), cycle_series(START, 20, 10)) for m in range(40)]
    d = F.estimate_flow(fleet, window_end=END, series_start=START - timedelta(days=5), stock_bbl=1e9).as_dict()
    assert len(d["days"]) == F.WINDOW_DAYS + 5
    assert d["well_observed_ships"] == 40
    assert d["observed_loads"] == sum(x["loads"] for x in d["days"] if x["date"] >= START.isoformat())
    assert d["days_aboard"] is not None
