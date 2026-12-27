"""Ships at all ports together, for the worldwide chart of the Ports page."""

from datetime import date, timedelta

from app.services.port_days import add_up_world, typical_wait
from app.types.port_presence import PortDayShips

FIRST = date(2026, 12, 14)


def _days(port_id, ships, known=range(14), wait=None):
    """``known``: numbers of the days, from the first one on. Day 13 is today."""
    return [PortDayShips(port_id, FIRST + timedelta(days=n), ships, 0, wait, wait, "history") for n in known]


def test_a_day_on_which_big_ports_were_silent_is_a_gap_and_not_a_fall():
    rows = _days(1, 100) + _days(2, 80, [n for n in range(14) if n != 5])
    world = add_up_world(rows)
    assert [day.inside for day in world] == [180] * 5 + [None] + [180] * 8
    assert world[5].day == FIRST + timedelta(days=5)


def test_a_port_that_was_added_later_is_not_a_rise():
    rows = _days(1, 100) + _days(2, 80, range(9, 14))
    assert {(day.inside, day.ports) for day in add_up_world(rows)} == {(100, 1)}


def test_a_small_port_that_is_unknown_for_a_day_leaves_no_gap():
    rows = _days(1, 100) + _days(2, 3, [n for n in range(14) if n != 5])
    assert add_up_world(rows)[5].inside == 100


def test_no_days_and_the_typical_wait():
    assert add_up_world([]) == []
    assert typical_wait([2, 6, 500]) == 4
    assert typical_wait([500, 700]) == 600
    assert typical_wait([]) is None
