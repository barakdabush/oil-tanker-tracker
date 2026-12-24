"""Distance between two ships whose AIS reports do not share the same times."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.separation import find_silence, separation_series

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _track(*fixes, speed=0.0):
    return [SimpleNamespace(time=T0 + timedelta(hours=h), latitude=lat, longitude=lon, speed=speed) for h, lat, lon in fixes]


def test_gap_closes_when_the_ships_meet():
    waiting = _track((0, 0, 0), (3, 0, 0), (6, 0, 0))
    arriving = _track((1, 1, 0), (5, 0, 0), (7, 0, 0))
    series = separation_series(waiting, arriving, [T0 + timedelta(hours=5)])
    assert series[0]["time"] == T0 + timedelta(hours=1)
    assert series[0]["distance_nm"] == pytest.approx(60, abs=0.5)  # One degree of latitude
    assert all(p["distance_nm"] == 0 for p in series if p["time"] >= T0 + timedelta(hours=5))
    assert not any(p["estimated"] for p in series if p["time"] <= T0 + timedelta(hours=6))


def test_long_silence_is_marked_as_a_guess():
    silent = _track((0, 0, 0), (1, 0, 0), (20, 0, 0))
    series = separation_series(_track(*((h, 0, 1) for h in range(21))), silent)
    assert [p["estimated"] for p in (series[0], series[-1])] == [False, True]


def test_date_line_is_crossed_the_short_way():
    series = separation_series(_track((0, 0, 179), (4, 0, -179)), _track((0, 0, 180), (4, 0, 180)))
    assert max(p["distance_nm"] for p in series) == pytest.approx(60, abs=0.5)


def test_no_shared_time_gives_no_series():
    assert separation_series(_track((0, 0, 0), (1, 0, 0)), _track((2, 0, 0), (3, 0, 0))) == []
    assert separation_series(_track((0, 0, 0)), _track((0, 0, 0), (3, 0, 0))) == []


def _leaving(until):
    """Beside (0, 0) for two hours, then north at 6 nm an hour."""
    return _track((0, 0, 0), *((h, 0.1 * (h - 2), 0) for h in range(2, until + 1)), speed=6.0)


@pytest.mark.parametrize("silent_first", [True, False])
def test_departure_from_a_ship_that_fell_silent_at_rest_is_estimated(silent_first):
    tracks = [_track((0, 0, 0), (2, 0, 0)), _leaving(12)]
    if not silent_first:
        tracks.reverse()
    silence = find_silence(*tracks)
    assert (silence.ship, silence.since) == (0 if silent_first else 1, T0 + timedelta(hours=2))
    series = separation_series(*tracks)
    assert all(p["estimated"] == (p["time"] > silence.since) for p in series)
    assert series[-1]["time"] == silence.assumed_until == T0 + timedelta(hours=12)
    assert series[-1]["distance_nm"] == pytest.approx(60, abs=0.5)


def test_estimate_runs_for_a_day_at_most():
    tracks = _track((0, 0, 0), (2, 0, 0)), _leaving(100)
    assert separation_series(*tracks)[-1]["time"] == T0 + timedelta(hours=26)


@pytest.mark.parametrize("speed", [9.0, None])
def test_no_position_is_assumed_for_a_ship_that_was_sailing(speed):
    tracks = _track((0, 0, 0), (2, 0, 0), speed=speed), _leaving(12)
    assert find_silence(*tracks).assumed_until is None
    series = separation_series(*tracks)
    assert series[-1]["time"] == T0 + timedelta(hours=2)
    assert not any(p["estimated"] for p in series)


def test_normal_wait_for_the_next_report_is_no_silence():
    tracks = _track((0, 0, 0), (2, 0, 0)), _track((0, 0, 0), (2.9, 0, 0))
    assert find_silence(*tracks) is None
    assert separation_series(*tracks)[-1]["time"] == T0 + timedelta(hours=2)
    assert find_silence(_track((0, 0, 0), (1, 0, 0)), _track((2, 0, 0), (9, 0, 0))) is None
