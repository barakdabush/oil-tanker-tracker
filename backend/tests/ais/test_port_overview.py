from datetime import datetime, timedelta, timezone

from app.utils.port_overview import (
    average_of_runs,
    compare_hours,
    compare_to_median,
    counts_agree,
    daily_series,
    median_of_days,
)

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
TODAY = NOW.date()


def test_percent_of_median():
    assert compare_to_median(25, 50) == {"value": 25, "median": 50, "pct_of_median": 50}
    assert compare_to_median(3, 0)["pct_of_median"] is None
    assert compare_to_median(3, None)["pct_of_median"] is None


def test_median_needs_a_week_of_known_days_and_skips_blind_unknown_and_current_ones():
    days = [TODAY - timedelta(days=n) for n in range(1, 11)]
    ships = {day: float(n) for n, day in enumerate(days, start=1)} | {TODAY: 99.0}
    assert median_of_days(ships, set(), TODAY) == 5.5
    assert median_of_days(ships | {days[0]: None}, {days[9]}, TODAY) == 5.5
    assert median_of_days(ships | dict.fromkeys(days[:4]), set(), TODAY) is None


def test_a_part_of_a_day_has_no_average():
    assert average_of_runs(1440, 144) == 10
    assert average_of_runs(500, 50) is None
    assert average_of_runs(0, 0) is None  # Counted once a day, before 2026-12-26


def test_the_history_must_be_close_to_the_stored_count():
    assert counts_agree(200, 180) and counts_agree(0, 2)
    assert not counts_agree(200, 160) and not counts_agree(0, 3)


def test_compare_hours_takes_a_typical_day_as_normal():
    def days_ago(n: int, hours: float):
        return (NOW - timedelta(days=n), hours)

    # 7 days with calls: one average each, whatever the number of calls that day
    samples = [days_ago(n, 50) for n in (1, 2, 3, 8, 9, 10)] + [days_ago(11, 40), days_ago(11, 60)]
    figures = compare_hours(samples + [days_ago(31, 1000)], set(), NOW)
    assert figures == {"value": 50, "median": 50, "pct_of_median": 100, "samples": 3}
    assert compare_hours(samples, {(NOW - timedelta(days=11)).date()}, NOW)["median"] is None
    assert compare_hours([], set(), NOW)["value"] is None


def test_daily_series_leaves_gaps_for_blind_and_unknown_days():
    yesterday, blind, unknown = (TODAY - timedelta(days=n) for n in (1, 2, 3))
    samples = [(NOW - timedelta(days=1), 10), (NOW - timedelta(days=1), 20), (NOW - timedelta(days=2), 99)]
    points = daily_series(
        {yesterday: 3.4, blind: 5.0, unknown: None}, {yesterday: 0.0}, {yesterday: 7.2}, {blind}, samples, [], TODAY,
        {"inside": 8, "waiting": 1, "inbound": None},
    )
    assert len(points) == 31
    assert points[-1] == {
        "date": TODAY, "inside": 8, "waiting": 1, "inbound": None, "time_in_port_hours": None, "wait_hours": None,
        "time_in_port_hours_7d": 15, "wait_hours_7d": None,
    }
    assert points[-2] == {
        "date": yesterday, "inside": 3.4, "waiting": 0, "inbound": 7.2, "time_in_port_hours": 15, "wait_hours": None,
        "time_in_port_hours_7d": 15, "wait_hours_7d": None,
    }
    assert points[-3]["inside"] is None and points[-3]["time_in_port_hours"] is None
    assert points[-4]["inside"] is None


def test_seven_day_average_weighs_calls_not_days():
    samples = [(NOW - timedelta(days=1), 10)] * 3 + [(NOW - timedelta(days=3), 50), (NOW - timedelta(days=8), 900)]
    points = daily_series({}, {}, {}, set(), [], samples, TODAY, {})
    assert points[-1]["wait_hours"] is None and points[-1]["wait_hours_7d"] == 20
