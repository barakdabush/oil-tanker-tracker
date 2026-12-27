"""The clock of a ship in a port restarts only when the ship went away."""

from datetime import datetime, timedelta, timezone

import pytest

from app.utils.port_calls import StateInterval
from app.utils.port_clock import lying_since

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
