"""The clock of a ship that lies still restarts only when the ship went away."""

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.port_calls import StateInterval
from app.utils.port_clock import floating_storage_times, lying_since

START = datetime(2026, 12, 20, tzinfo=timezone.utc)
HERE, ONE_AND_A_HALF_KM_AWAY = (25.2, 56.5), (25.2135, 56.5)


def _since(*periods):
    """Hours after START at which the clock of the last period started. A period: state, first hour, and optional place and port."""
    rows = []
    for state, hour, *rest in periods:
        place, port_id = (*rest, *(HERE, 9)[len(rest):])
        rows.append(StateInterval(state, port_id, START + timedelta(hours=hour), None, *(place or (None, None))))
    return (lying_since(rows) - START) / timedelta(hours=1)


WAITS, BERTH, SILENT, SAILS = "anchored_waiting", "at_port", "dark", "in_transit_laden"


@pytest.mark.parametrize("periods", [
    [(WAITS, 0), (WAITS, 30)],
    [(WAITS, 0), (SILENT, 20), (WAITS, 60)],
    [(WAITS, 0), (SILENT, 20), ("out_of_range", 30), (WAITS, 60)],
    [(WAITS, 0), (SILENT, 40), (WAITS, 80), (SILENT, 90), (WAITS, 130)],  # Two silences, together over 48 hours
    [(WAITS, 0), (WAITS, 30, HERE, 11)],  # Another port, as when the ship reports another destination
    [(WAITS, 0), (SAILS, 20), (WAITS, 21)],  # One wrong speed
    [(WAITS, 0), (BERTH, 20), (WAITS, 21)],
    [(WAITS, 0), ("sts_transfer", 20), (WAITS, 50)],
    [(WAITS, 0, ONE_AND_A_HALF_KM_AWAY), (SILENT, 20), (WAITS, 60)],  # Shifted before the silence, in the same anchorage
], ids=str)
def test_the_clock_keeps_running_while_the_ship_lies_there(periods):
    assert _since(*periods) == 0


@pytest.mark.parametrize("periods", [
    [(SAILS, 0), (WAITS, 60)],
    [(WAITS, 0), (SILENT, 17), (WAITS, 60)],  # The silence began 6 hours before the state
    [(WAITS, 0), (SILENT, 40), (WAITS, 60, ONE_AND_A_HALF_KM_AWAY)],
    [(WAITS, 0), ("idle_drifting", 40), ("idle_drifting", 50, ONE_AND_A_HALF_KM_AWAY), (WAITS, 60)],
    [(WAITS, 0), (SAILS, 57), (WAITS, 60)],
    [(WAITS, 0), (BERTH, 60)],  # Its time at berth starts
    [(WAITS, 0), (BERTH, 40), (WAITS, 60)],
    [(WAITS, 0), (SILENT, 40, None), (WAITS, 60)],  # We do not know where it went silent
], ids=str)
def test_the_clock_restarts_when_the_ship_went_away(periods):
    assert _since(*periods) == 60


IDLE, STORAGE, TEN_KM_AWAY, FAR_AWAY = "idle_drifting", "floating_storage", (25.29, 56.5), (25.5, 56.5)


@pytest.mark.parametrize("periods, since", [
    ([(IDLE, 0), (STORAGE, 168)], 0),  # The new name after a week does not start a new week
    ([(IDLE, 0), (SILENT, 40), (IDLE, 60, TEN_KM_AWAY)], 0),  # It drifted
    ([(IDLE, 0), (SILENT, 40), (IDLE, 60, FAR_AWAY)], 60),
    ([(IDLE, 0), (SAILS, 50), (IDLE, 60)], 60),
    ([(IDLE, 0), (WAITS, 50), (IDLE, 60)], 60),
], ids=str)
def test_the_clock_of_a_ship_that_lies_still_at_sea(periods, since):
    assert _since(*periods) == since


def _periods(*rows):
    """State, first hour, last hour or None, cargo."""
    at = lambda hour: None if hour is None else START + timedelta(hours=hour)  # noqa: E731
    return [StateInterval(state, None, at(first), at(last), *HERE, cargo) for state, first, last, cargo in rows]


@pytest.mark.parametrize("rows, hours", [
    ([(IDLE, 0, 200, "laden")], [(168, 200)]),
    ([(IDLE, 0, 160, "laden")], []),
    ([(IDLE, 0, 200, "ballast")], []),
    ([(IDLE, 0, 200, "unknown")], []),
    ([(IDLE, 0, None, "laden")], [(168, 300)]),  # Nobody ended it, so until the ship was heard last
    ([(IDLE, 0, 100, "laden"), (SILENT, 100, 120, "laden"), (IDLE, 120, 200, "laden")], [(168, 200)]),
    ([(IDLE, 0, 168, "laden"), (STORAGE, 168, 169, "laden"), (IDLE, 169, 190, "laden")], [(168, 169), (169, 190)]),
], ids=str)
def test_floating_storage_starts_after_a_week(rows, hours):
    found = floating_storage_times(_periods(*rows), START + timedelta(hours=300), is_storage_place=lambda *_: True)
    assert [tuple((moment - START) / timedelta(hours=1) for moment in when) for when in found] == hours


def test_a_period_in_a_port_is_no_floating_storage():
    periods = _periods((IDLE, 0, 200, "laden"))
    assert list(floating_storage_times(periods, START + timedelta(hours=300), is_storage_place=lambda *_: False)) == []
