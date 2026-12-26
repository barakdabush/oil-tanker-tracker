"""What is usual at a port, to compare the ships there now with."""

from datetime import date, timedelta

from app.services.port_usual import summarize_days
from app.types.port_presence import ShipsInPort

TODAY = date(2026, 12, 27)


def _days(count, first=1, ships=ShipsInPort(10.4, 3.0)):
    return {TODAY - timedelta(days=age): ships for age in range(first, first + count)}


def test_too_little_history_is_unknown():
    usual = summarize_days(_days(6), TODAY)
    assert (usual.average_inside, usual.berth_capacity) == (None, None)
    assert summarize_days({}, TODAY)[1:4] == (None, None, None)


def test_average_capacity_and_the_last_week():
    usual = summarize_days(_days(20) | _days(20, first=40, ships=ShipsInPort(20.6, 9.4)), TODAY)
    assert usual.average_inside == 10.4  # Only the last 30 days
    assert usual.berth_capacity == 21
    assert (usual.days, usual.most_ships) == (40, 30.0)
    assert (usual.recent_days, usual.recent_inside, usual.recent_waiting) == (7, 10.4, 3.0)
