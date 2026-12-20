"""Barrels moved per day (app/utils/oil_flow.py)."""

import math
from datetime import date, timedelta

import pytest

from app.utils import oil_flow as F
from app.utils.cargo import estimate_laden_barrels_from_dwt

VLCC = F.ShipSpec(1, 330.0, 60.0, 300_000.0, None, None)  # class drafts 10.0 .. 21.5 m
CAP = estimate_laden_barrels_from_dwt(300_000.0)
END = date(2027, 1, 31)  # window entirely after DRAFTS_RELIABLE_SINCE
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
    assert est.weighting == "pooled"  # no stock split given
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


def test_drafts_before_scale_fix_are_ignored():
    # stored before the 4f585ee fix: real 8.8 m reads 0.88 (rejected anyway), and any day before
    # the cutoff is dropped even if the value happens to look valid
    early = F.DRAFTS_RELIABLE_SINCE - timedelta(days=1)
    series = F.clean_series(VLCC, [(early, 10.0), (F.DRAFTS_RELIABLE_SINCE, 21.5)])
    assert series == [(F.DRAFTS_RELIABLE_SINCE, 21.5)]


def test_window_is_clamped_to_reliable_drafts():
    end = F.DRAFTS_RELIABLE_SINCE + timedelta(days=9)  # only 10 usable days
    fleet = [(ship(m), cycle_series(F.DRAFTS_RELIABLE_SINCE, 4, 2, n=10)) for m in range(40)]
    est = F.estimate_flow(fleet, window_end=end, series_start=end - timedelta(days=44), stock_bbl=1e9)
    assert est.window_start == F.DRAFTS_RELIABLE_SINCE
    assert est.days[0].day == F.DRAFTS_RELIABLE_SINCE
    assert est.turnover.per_day is None and est.flow_bbl_d is None  # under MIN_WINDOW_DAYS


def test_crude_size_reversal_is_a_typo_but_small_tankers_keep_it():
    d0 = START
    flip = [(d0, 10.0), (d0 + timedelta(days=1), 21.5), (d0 + timedelta(days=2), 10.0)]
    steps, dropped = F.drop_reversals(VLCC, F.detect_steps(VLCC, flip))
    assert steps == [] and dropped == 2
    mr = F.ShipSpec(2, 183.0, 32.0, 50_000.0, None, None)  # MR: real 1-2 day cycles happen
    small = [(d0, 6.5), (d0 + timedelta(days=1), 11.5), (d0 + timedelta(days=2), 6.5)]
    steps, dropped = F.drop_reversals(mr, F.detect_steps(mr, small))
    assert len(steps) == 2 and dropped == 0


def test_band_weighting_uses_each_band_rate_on_its_own_stock():
    # as on live data: fast product tankers outnumber crude carriers among well-observed ships,
    # while crude carriers hold most of the stock
    vlccs = [(ship(m), cycle_series(START - timedelta(days=m % 40), 40, 20, n=F.WINDOW_DAYS + 40)) for m in range(40)]
    mrs = [
        (F.ShipSpec(1000 + m, 183.0, 32.0, 50_000.0, None, None),
         cycle_series(START - timedelta(days=m % 10), 10, 5, laden=12.0, ballast=6.0, n=F.WINDOW_DAYS + 10))
        for m in range(200)
    ]
    kw = dict(window_end=END, series_start=START, stock_bbl=1e9, stock_low_bbl=8e8, stock_high_bbl=1.2e9)
    weighted = F.estimate_flow(vlccs + mrs, stock_band_share={"crude": 0.8, "product": 0.2}, **kw)
    pooled = F.estimate_flow(vlccs + mrs, **kw)
    assert weighted.weighting == "by_band"
    crude, product = weighted.bands["crude"], weighted.bands["product"]
    assert crude["turnover_source"] == product["turnover_source"] == "own"
    assert crude["turnover_per_day"] == pytest.approx(1 / 20, rel=0.2)   # laden 20 days per cycle
    assert product["turnover_per_day"] == pytest.approx(1 / 5, rel=0.2)  # laden 5 days per cycle
    assert weighted.flow_bbl_d == pytest.approx(
        1e9 * (0.8 * crude["turnover_per_day"] + 0.2 * product["turnover_per_day"]), rel=1e-3
    )
    # the pooled rate is pulled up by the fast product tankers: weighting lowers the flow here
    assert weighted.flow_bbl_d < pooled.flow_bbl_d
    assert weighted.flow_low_bbl_d <= weighted.flow_bbl_d <= weighted.flow_high_bbl_d


def test_band_with_too_few_ships_borrows_pooled_rate():
    mrs = [
        (F.ShipSpec(1000 + m, 183.0, 32.0, 50_000.0, None, None),
         cycle_series(START - timedelta(days=m % 10), 10, 5, laden=12.0, ballast=6.0, n=F.WINDOW_DAYS + 10))
        for m in range(40)
    ]
    est = F.estimate_flow(mrs, window_end=END, series_start=START, stock_bbl=1e9,
                          stock_band_share={"crude": 0.5, "product": 0.5})
    assert est.bands["crude"]["turnover_source"] == "pooled"
    assert est.bands["crude"]["well_observed_ships"] == 0
    assert est.flow_bbl_d == pytest.approx(est.turnover.per_day * 1e9, rel=1e-3)
