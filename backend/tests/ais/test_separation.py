"""Distance between two ships whose AIS reports do not share the same times."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.separation import separation_series

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _track(*fixes):
    return [SimpleNamespace(time=T0 + timedelta(hours=h), latitude=lat, longitude=lon) for h, lat, lon in fixes]


def test_gap_closes_when_the_ships_meet():
    waiting = _track((0, 0, 0), (3, 0, 0), (6, 0, 0))
    arriving = _track((1, 1, 0), (5, 0, 0), (7, 0, 0))
    series = separation_series(waiting, arriving, [T0 + timedelta(hours=5)])
    assert (series[0]["time"], series[-1]["time"]) == (T0 + timedelta(hours=1), T0 + timedelta(hours=6))
    assert series[0]["distance_nm"] == pytest.approx(60, abs=0.5)  # One degree of latitude
    assert all(p["distance_nm"] == 0 for p in series if p["time"] >= T0 + timedelta(hours=5))
    assert not any(p["estimated"] for p in series)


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
