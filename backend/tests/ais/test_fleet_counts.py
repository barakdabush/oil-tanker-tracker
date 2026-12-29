"""The dashboard counts ships by what they do now. The same query runs on PostgreSQL in tests/data_checks."""

import inspect
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.schemas import AISGapResponse
from app.services import vessel_state_classifier
from app.services.fleet_counts import STATES_BY_GROUP, fleet_query
from app.services.mmsi_changes import PROBABLY_CHANGED_MMSI
from app.utils.ais_coverage_grid import CoverageGrid, classify_silence

NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)


def _sql() -> str:
    return str(fleet_query(NOW).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _states_of_the_classifier() -> set[str]:
    source = inspect.getsource(vessel_state_classifier.classify_vessel_state_with_reason)
    return set(re.findall(r'return "(\w+)"', source)) | set(re.findall(r'"(in_transit_\w+)"', source))


def test_every_state_of_a_ship_we_hear_has_one_group():
    grouped = [state for states in STATES_BY_GROUP.values() for state in states]
    assert len(grouped) == len(set(grouped))
    assert set(grouped) == _states_of_the_classifier() - {"dark", "out_of_range"}


def test_waiting_and_drifting_ships_are_not_at_port():
    assert STATES_BY_GROUP["at_port"] == ("at_port",)
    assert "anchored_waiting" in STATES_BY_GROUP["waiting"]
    assert "idle_drifting" in STATES_BY_GROUP["stopped_at_sea"]


def test_only_ships_heard_in_the_last_hours_sail_or_lie_in_port():
    sql = _sql()
    assert "last_speed" not in sql
    heard = f"coalesce(vessels.last_seen >= '{NOW - timedelta(hours=6)}', false)"
    for group in STATES_BY_GROUP:
        column = next(line for line in re.split(r"(?=count\(\*\))", sql) if f"AS {group}" in line)
        assert f"WHERE {heard} AND vessels.operational_state IN" in column


EVERYWHERE = CoverageGrid(frozenset((lat, lon) for lat in range(-10, 10) for lon in range(-10, 10)))


def _is_dark(status: str, reason: str) -> bool:
    return AISGapResponse(id=uuid4(), mmsi=1, gap_start=NOW, status=status, silence_reason=reason).possibly_dark


@pytest.mark.parametrize(
    ("grid", "speed", "near_port", "expected"),
    [
        (EVERYWHERE, 12, False, True),  # Sailed where we hear ships
        (EVERYWHERE, 0, True, False),  # Most likely arrived
        (EVERYWHERE, 0.2, False, False),  # At anchor or adrift
        (EVERYWHERE, None, False, False),
        (CoverageGrid(frozenset()), 12, False, False),  # Not known where we hear ships
    ],
)
def test_only_a_ship_that_went_silent_under_way_is_possibly_dark(grid, speed, near_port, expected):
    verdict, reason = classify_silence(grid, 0.5, 0.5, speed, 90, 8, near_port=near_port)
    assert verdict == "dark"  # The stored verdict stays as it was: the map and the ship states use it
    assert _is_dark("extended_dark", reason) is expected


def test_a_ship_that_was_heard_under_another_number_or_is_back_is_not_dark():
    assert not _is_dark("dark", PROBABLY_CHANGED_MMSI)
    assert not _is_dark("resolved", "silent_inside_coverage")


def test_the_dark_count_looks_at_the_reason():
    column = next(line for line in re.split(r"(?=count\(\*\))", _sql()) if "AS currently_dark" in line)
    assert "open_gap.silence_reason IN ('silent_inside_coverage')" in column
