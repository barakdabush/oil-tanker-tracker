from datetime import date, datetime, timedelta, timezone

from app.utils.port_overview import (
    compare_hours,
    compare_to_median,
    daily_series,
    median_daily_count,
    median_recorded_count,
)

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
TODAY = NOW.date()


def test_percent_of_median():
    assert compare_to_median(25, 50) == {"value": 25, "median": 50, "pct_of_median": 50}
    assert compare_to_median(3, 0)["pct_of_median"] is None
    assert compare_to_median(3, None)["pct_of_median"] is None


def test_median_daily_count_treats_missing_days_as_empty_and_skips_blind_days():
    days = [TODAY - timedelta(days=n) for n in range(1, 11)]
    counts = {day: 4 for day in days[:4]} | {TODAY: 99}
    assert median_daily_count(counts, set(), days[-1], TODAY) == 0  # 4 busy, 6 empty
    assert median_daily_count(counts, set(days[7:]), days[-1], TODAY) == 4  # 4 busy, 3 empty


def test_median_daily_count_needs_a_week_of_history():
    assert median_daily_count({}, set(), None, TODAY) is None
    assert median_daily_count({}, set(), date(2026, 12, 20), TODAY) is None


def test_compare_hours_takes_a_typical_day_as_normal():
    def days_ago(n: int, hours: float):
        return (NOW - timedelta(days=n), hours)

    # 7 days with calls: one average each, whatever the number of calls that day
    samples = [days_ago(n, 50) for n in (1, 2, 3, 8, 9, 10)] + [days_ago(11, 40), days_ago(11, 60)]
    figures = compare_hours(samples + [days_ago(31, 1000)], set(), NOW)
    assert figures == {"value": 50, "median": 50, "pct_of_median": 100, "samples": 3}
    assert compare_hours(samples, {(NOW - timedelta(days=11)).date()}, NOW)["median"] is None
    assert compare_hours([], set(), NOW)["value"] is None


def test_daily_series_leaves_gaps_for_blind_days_and_averages_hours():
    yesterday, blind = TODAY - timedelta(days=1), TODAY - timedelta(days=2)
    samples = [(NOW - timedelta(days=1), 10), (NOW - timedelta(days=1), 20), (NOW - timedelta(days=2), 99)]
    points = daily_series({yesterday: 3}, {}, {yesterday: 7}, {blind}, TODAY - timedelta(days=5), samples, [], TODAY, {"inside": 8, "waiting": 1, "inbound": 2})
    assert len(points) == 31
    assert points[-1] == {"date": TODAY, "inside": 8, "waiting": 1, "inbound": 2, "time_in_port_hours": None, "wait_hours": None,
                          "time_in_port_hours_7d": 15, "wait_hours_7d": None}
    points = points[:-1]
    assert points[-1] == {"date": yesterday, "inside": 3, "waiting": 0, "inbound": 7, "time_in_port_hours": 15, "wait_hours": None,
                          "time_in_port_hours_7d": 15, "wait_hours_7d": None}
    assert points[-2]["inside"] is None and points[-2]["time_in_port_hours"] is None
    assert points[-3]["inside"] == 0
    assert points[0]["inside"] is None  # before the port was tracked


def test_median_recorded_count_ignores_unrecorded_blind_and_current_days():
    days = [TODAY - timedelta(days=n) for n in range(1, 9)]
    counts = {day: n for n, day in enumerate(days, start=1)} | {TODAY: 99}
    assert median_recorded_count(counts, {days[-1]}, TODAY) == 4
    assert median_recorded_count({day: 1 for day in days[:6]}, set(), TODAY) is None


def test_seven_day_average_weighs_calls_not_days():
    samples = [(NOW - timedelta(days=1), 10)] * 3 + [(NOW - timedelta(days=3), 50), (NOW - timedelta(days=8), 900)]
    points = daily_series({}, {}, {}, set(), None, [], samples, TODAY, {})
    assert points[-1]["wait_hours"] is None and points[-1]["wait_hours_7d"] == 20
