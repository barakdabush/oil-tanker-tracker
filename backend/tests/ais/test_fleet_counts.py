"""The dashboard counts ships by what they do now. The same query runs on PostgreSQL in tests/data_checks."""

import inspect
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy.dialects import postgresql

from app.services import vessel_state_classifier
from app.services.fleet_counts import STATES_BY_GROUP, fleet_query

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
