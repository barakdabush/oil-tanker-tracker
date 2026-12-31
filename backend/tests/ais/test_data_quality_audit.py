"""The admin check of the stored market data."""

from datetime import date, timedelta

from app.services.data_quality_audit import _audit_numeric_series


def test_data_quality_audit_catches_nulls_outliers_and_flatlines():
    d0 = date(2026, 1, 1)
    dates = [d0 + timedelta(days=i) for i in range(20)]
    # Stuck value for 12 days + one 50% jump + one negative out-of-range value
    vals = [80.0] * 12 + [125.0, 82.0, -5.0, None, None, None, None, None]
    res = _audit_numeric_series(
        "brent_close_usd",
        vals,
        dates,
        min_ok=10.0,
        max_ok=250.0,
        max_daily_pct_jump=15.0,
    )
    assert res["status"] == "CRITICAL"
    assert res["null_pct"] == 25.0
    assert res["out_of_range_count"] == 1
    assert res["extreme_jump_count"] >= 1
    assert res["max_stuck_run"] == 12
