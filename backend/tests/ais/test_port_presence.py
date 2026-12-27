"""Which source gives the average number of ships at a port on a past day."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

from app.services import port_presence
from app.services.port_presence import _silent_shares, _without_false_zeros, choose_source, replay_error
from app.types.port_presence import HISTORY, REPLAY, UNKNOWN, PortDay, PortHistory, ShipsInPort


def _port(average, at_midnight, stored):
    return PortHistory(ShipsInPort(average, 0), ShipsInPort(at_midnight, 0), ShipsInPort(stored, 0))


SURE, UNSURE = _port(50.0, 52, 50), _port(5.0, 5, 40)


def test_history_is_used_where_it_agrees_with_the_count_at_midnight():
    assert choose_source({1: SURE, 2: UNSURE}, None, False) == [
        PortDay(1, SURE.average, HISTORY), PortDay(2, None, UNKNOWN),
    ]


def test_a_replay_fills_the_other_ports_and_an_empty_port_is_empty():
    assert choose_source({1: SURE, 2: UNSURE, 3: UNSURE}, {1: ShipsInPort(20, 0), 2: ShipsInPort(38.5, 0)}, False) == [
        PortDay(1, SURE.average, HISTORY), PortDay(2, ShipsInPort(38.5, 0), REPLAY), PortDay(3, ShipsInPort(0, 0), REPLAY),
    ]


def test_before_the_port_areas_changed_the_areas_of_today_count():
    # Both counts of that time agree, but for the old area
    assert choose_source({1: SURE}, {1: ShipsInPort(20, 0)}, True) == [PortDay(1, ShipsInPort(20, 0), REPLAY)]
    assert choose_source({1: SURE}, {1: ShipsInPort(51, 0)}, True) == [PortDay(1, SURE.average, HISTORY)]


def test_the_replay_is_judged_by_the_ports_with_a_sure_history():
    history = {1: SURE, 2: UNSURE}
    assert replay_error(history, {1: ShipsInPort(45, 0), 2: ShipsInPort(999, 0)}) == 0.1
    assert replay_error(history, {}) == 1
    assert replay_error({2: UNSURE}, {2: ShipsInPort(5, 0)}) is None


def test_the_log_shows_the_silent_share_of_ports_near_the_limit():
    def port(heard, silent, silent_at_midnight=0):
        return PortHistory(ShipsInPort(heard, 0), ShipsInPort(heard, 0), ShipsInPort(heard, 0), silent, silent_at_midnight)

    history = {35: port(38.0, 62.0), 9: port(86.0, 14.0), 25: port(97.0, 3.0), 28: port(9.0, 1.0, 12), 1: port(0.0, 0.0)}
    assert _silent_shares(history) == "35 62%*, 9 14%, 28 10%*"


async def test_an_empty_port_is_unknown_when_no_ship_was_heard_near_it(monkeypatch):
    nothing_heard_at_port_3 = AsyncMock(return_value={3})
    monkeypatch.setattr(port_presence, "silent_ports_before", nothing_heard_at_port_3)
    busy, empty = PortDay(1, SURE.average, HISTORY), PortDay(2, ShipsInPort(0, 0), HISTORY)
    results = [busy, empty, PortDay(3, ShipsInPort(0, 0), REPLAY), PortDay(4, None, UNKNOWN)]
    assert await _without_false_zeros(MagicMock(), date(2026, 12, 20), results) == [
        busy, empty, PortDay(3, None, UNKNOWN), PortDay(4, None, UNKNOWN),
    ]
    # Only the ports without ships are looked up
    assert nothing_heard_at_port_3.call_args.args[1] == {2, 3}
