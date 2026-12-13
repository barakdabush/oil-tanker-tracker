"""Unit tests for live futures curve schedule/classification and deep forecast snapshot scoring."""

from datetime import date

from app.models.deep_forecast_snapshot import DeepForecastSnapshot
from app.services.deep_forecast_tracker import _score_snapshot
from app.services.futures_curve_fetcher import build_contract_schedule, classify_curve_structure


def test_build_contract_schedule_wti_and_brent():
    sched_cl = build_contract_schedule("CL=F", today=date(2026, 12, 2))
    assert len(sched_cl) == 6
    assert sched_cl[0]["contract"] == "CLF27.NYM"
    assert sched_cl[0]["months_out"] == 1
    assert sched_cl[-1]["contract"] == "CLZ27.NYM"
    assert sched_cl[-1]["months_out"] == 12

    sched_bz = build_contract_schedule("BZ=F", today=date(2026, 12, 2))
    assert sched_bz[0]["contract"] == "BZG27.NYM"
    assert sched_bz[-1]["contract"] == "BZF28.NYM"


def test_classify_curve_structure():
    assert classify_curve_structure(-12.0) == "Steep Backwardation"
    assert classify_curve_structure(-2.5) == "Backwardation"
    assert classify_curve_structure(0.3) == "Flat"
    assert classify_curve_structure(2.8) == "Contango"
    assert classify_curve_structure(7.5) == "Steep Contango"


def test_score_snapshot_calculates_hit_and_bands():
    snap = DeepForecastSnapshot(
        symbol="BZ=F",
        as_of_date=date(2026, 11, 20),
        horizon="5d",
        days=5,
        spot_price_usd=90.0,
        predicted_price_usd=91.8,
        predicted_return_pct=2.0,
        band70_low_usd=87.0,
        band70_high_usd=95.0,
        band90_low_usd=84.0,
        band90_high_usd=98.0,
        direction="bullish",
        conviction="High",
    )
    _score_snapshot(snap, date(2026, 11, 27), 92.7)
    assert snap.target_date == date(2026, 11, 27)
    assert snap.actual_price_usd == 92.7
    assert abs(snap.actual_return_pct - 3.0) < 0.05
    assert snap.hit_direction is True
    assert snap.in_band70 is True
    assert snap.in_band90 is True
    assert abs(snap.abs_err_pct - 1.0) < 0.05
    assert snap.scored_at is not None


def test_settled_bars_excludes_intraday_today():
    from app.services.deep_forecast_tracker import _settled_bars

    bars = {
        "BZ=F": [
            {"bar_date": date(2026, 12, 10), "close": 90.18},
            {"bar_date": date(2026, 12, 11), "close": 83.04},
            {"bar_date": date(2026, 12, 12), "close": 84.50},
        ]
    }
    settled = _settled_bars(bars, today_utc=date(2026, 12, 11))
    assert [b["bar_date"] for b in settled["BZ=F"]] == [date(2026, 12, 10)]

