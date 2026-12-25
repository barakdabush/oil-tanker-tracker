"""Current port figures compared with the port's own median."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Iterable, Optional

COUNT_WINDOW_DAYS = 30
MIN_COUNT_DAYS = 7
PERIOD_DAYS = 7
# A run every 10 minutes makes 144 a day. With fewer than three quarters it is a part of a day, not a day
MIN_RUNS_PER_DAY = 108
MAX_COUNT_DIFFERENCE = 3
MAX_COUNT_DIFFERENCE_SHARE = 0.25


def percent_of_median(value: Optional[float], baseline: Optional[float]) -> Optional[int]:
    if value is None or not baseline:
        return None
    return round(value / baseline * 100)


def compare_to_median(value: Optional[float], baseline: Optional[float]) -> dict:
    return {
        "value": None if value is None else round(value, 1),
        "median": None if baseline is None else round(baseline, 1),
        "pct_of_median": percent_of_median(value, baseline),
    }


def average_of_runs(total: int, runs: int) -> Optional[float]:
    """Average over a day of a number that is counted every 10 minutes. None when too little of the day was counted."""
    return round(total / runs, 2) if runs >= MIN_RUNS_PER_DAY else None


def counts_agree(from_history: int, at_midnight: int) -> bool:
    """Whether two counts of the ships at a port at the same moment are close enough to trust the history."""
    allowed = max(MAX_COUNT_DIFFERENCE, MAX_COUNT_DIFFERENCE_SHARE * max(from_history, at_midnight))
    return abs(from_history - at_midnight) <= allowed


def median_of_days(ships_by_day: dict[date, Optional[float]], blind_days: set[date], today: date) -> Optional[float]:
    """Median of the finished days in the window. A day with no value is unknown, not empty."""
    start = today - timedelta(days=COUNT_WINDOW_DAYS)
    ships = [
        value for day, value in ships_by_day.items()
        if start <= day < today and day not in blind_days and value is not None
    ]
    return float(median(ships)) if len(ships) >= MIN_COUNT_DAYS else None


def daily_series(
    inside: dict[date, Optional[float]],
    waiting: dict[date, Optional[float]],
    inbound: dict[date, Optional[float]],
    blind_days: set[date],
    stays: Iterable[tuple[datetime, float]],
    waits: Iterable[tuple[datetime, float]],
    today: date,
    live_counts: dict[str, Optional[int]],
) -> list[dict]:
    """One point per finished UTC day (ships: the average over the day), then today: the ships now and the
    hours finished so far.

    None where the tracker was blind or has nothing to average.
    """

    def hours_by_day(samples) -> dict[date, float]:
        grouped: dict[date, list[float]] = defaultdict(list)
        for finished_at, hours in samples:
            grouped[finished_at.astimezone(timezone.utc).date()].append(hours)
        return {day: round(mean(values), 1) for day, values in grouped.items()}

    def trailing_average(samples, last_day: date) -> Optional[float]:
        """Average over every call of the 7 days ending on `last_day`, blind days left out."""
        first_day = last_day - timedelta(days=PERIOD_DAYS - 1)
        values = [
            hours
            for finished_at, hours in samples
            if first_day <= (day := finished_at.astimezone(timezone.utc).date()) <= last_day
            and day not in blind_days
        ]
        return round(mean(values), 1) if values else None

    stays, waits = list(stays), list(waits)
    stay_hours, wait_hours = hours_by_day(stays), hours_by_day(waits)
    points = []
    for age in range(COUNT_WINDOW_DAYS, -1, -1):
        day = today - timedelta(days=age)
        seen = day not in blind_days
        points.append({
            "date": day,
            "inside": inside.get(day) if seen else None,
            "waiting": waiting.get(day) if seen else None,
            "inbound": inbound.get(day) if seen else None,
            "time_in_port_hours": stay_hours.get(day) if seen else None,
            "wait_hours": wait_hours.get(day) if seen else None,
            "time_in_port_hours_7d": trailing_average(stays, day),
            "wait_hours_7d": trailing_average(waits, day),
        })
    points[-1].update(live_counts)
    return points


def compare_hours(
    samples: Iterable[tuple[datetime, float]], blind_days: set[date], now: datetime
) -> dict:
    """Average of the last 7 days against a typical day of the 30-day window.

    Normal is the median of the daily averages, the same days the graph draws. Days with
    no call have no average and are left out.
    """
    today = now.astimezone(timezone.utc).date()
    current, days = [], defaultdict(list)
    for finished_at, hours in samples:
        if now - finished_at < timedelta(days=PERIOD_DAYS):
            current.append(hours)
        day = finished_at.astimezone(timezone.utc).date()
        if today - timedelta(days=COUNT_WINDOW_DAYS) <= day < today and day not in blind_days:
            days[day].append(hours)
    averages = [mean(values) for values in days.values()]
    baseline = median(averages) if len(averages) >= MIN_COUNT_DAYS else None
    return {**compare_to_median(mean(current) if current else None, baseline), "samples": len(current)}
