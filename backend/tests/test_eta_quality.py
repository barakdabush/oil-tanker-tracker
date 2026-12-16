from datetime import datetime, timedelta, timezone

from app.services.eta_quality import effective_eta

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def test_valid_future_reported_eta_is_kept():
    eta = NOW + timedelta(hours=10)
    out, src, stale = effective_eta(eta, NOW + timedelta(hours=12), "on_time", now=NOW)
    assert (out, src, stale) == (eta, "reported", False)


def test_past_reported_eta_falls_back_to_calculated():
    calc = NOW + timedelta(hours=4)
    out, src, stale = effective_eta(NOW - timedelta(days=40), calc, "stale_eta", now=NOW)
    assert (out, src, stale) == (calc, "calculated", True)


def test_past_eta_without_stale_status_still_flagged_when_beyond_tolerance():
    calc = NOW + timedelta(hours=4)
    out, src, stale = effective_eta(NOW - timedelta(hours=30), calc, "overdue", now=NOW)
    assert src == "calculated" and stale is True


def test_stale_without_calculated_returns_none():
    out, src, stale = effective_eta(NOW - timedelta(days=40), None, "stale_eta", now=NOW)
    assert (out, src, stale) == (None, "none", True)


def test_arrived_keeps_history_not_stale():
    eta = NOW - timedelta(days=2)
    out, src, stale = effective_eta(eta, None, "arrived", now=NOW)
    assert (out, src, stale) == (eta, "reported", False)


def test_implausibly_far_future_eta_is_stale():
    out, src, stale = effective_eta(NOW + timedelta(days=300), None, "on_time", now=NOW)
    assert stale is True and out is None


def test_naive_datetimes_are_treated_as_utc():
    eta = (NOW + timedelta(hours=3)).replace(tzinfo=None)
    out, src, _ = effective_eta(eta, None, "on_time", now=NOW)
    assert src == "reported"
