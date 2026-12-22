"""Current port figures compared with the port's own median."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Iterable, Optional

COUNT_WINDOW_DAYS = 30
MIN_COUNT_DAYS = 7
PERIOD_DAYS = 7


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


def median_daily_count(
    counts_by_day: dict[date, int],
    blind_days: set[date],
    tracked_since: Optional[date],
    today: date,
) -> Optional[float]:
    """Median of the finished days in the window. A tracked day with no row means an empty port."""
    if tracked_since is None:
        return None
    day = max(tracked_since, today - timedelta(days=COUNT_WINDOW_DAYS))
    counts = []
    while day < today:
        if day not in blind_days:
            counts.append(counts_by_day.get(day, 0))
        day += timedelta(days=1)
    return float(median(counts)) if len(counts) >= MIN_COUNT_DAYS else None


def median_recorded_count(counts_by_day: dict[date, int], blind_days: set[date], today: date) -> Optional[float]:
    """Like `median_daily_count`, for figures recorded as zero too: a day with no row is unknown."""
    start = today - timedelta(days=COUNT_WINDOW_DAYS)
    counts = [n for day, n in counts_by_day.items() if start <= day < today and day not in blind_days]
    return float(median(counts)) if len(counts) >= MIN_COUNT_DAYS else None


def daily_series(
    berthed: dict[date, int],
    waiting: dict[date, int],
    inbound: dict[date, int],
    blind_days: set[date],
    tracked_since: Optional[date],
    stays: Iterable[tuple[datetime, float]],
    waits: Iterable[tuple[datetime, float]],
    today: date,
    live_counts: dict[str, int],
) -> list[dict]:
    """One point per finished UTC day, then today: live counts and the hours finished so far.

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
        counted = seen and tracked_since is not None and day >= tracked_since
        points.append({
            "date": day,
            "inside": berthed.get(day, 0) if counted else None,
            "waiting": waiting.get(day, 0) if counted else None,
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
