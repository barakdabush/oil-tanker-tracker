"""Chokepoints of a silence are shown as estimates, never where a passage was counted."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.journey import VesselJourneyResponse
from app.services import journey_passages
from app.services.passage_lines import build_passage_line

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
_MIGRATION = Path(__file__).parents[2] / "migrations/versions/20270115_add_chokepoint_passages.py"
_spec = importlib.util.spec_from_file_location("passage_migration", _MIGRATION)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

LINES, CHOKEPOINTS = [], {}
for number, known in enumerate(migration._KNOWN + migration._NEW, start=1):
    points = tuple(tuple(map(float, pair.split())) for pair in known.line.split(","))
    LINES.append(build_passage_line(number, known.name, points))
    CHOKEPOINTS[number] = SimpleNamespace(
        id=number, name=known.name, inward_label=known.inward, outward_label=known.outward
    )


def _track(start, end, hours):
    return [
        SimpleNamespace(time=START, latitude=start[0], longitude=start[1]),
        SimpleNamespace(time=START + timedelta(hours=hours), latitude=end[0], longitude=end[1]),
    ]


def _found(start, end, hours):
    passages = journey_passages.estimated_passages(_track(start, end, hours), LINES, CHOKEPOINTS)
    return {p["name"]: p for p in passages}


def test_silence_from_the_gulf_to_china_passes_hormuz_and_malacca():
    found = _found((26.0, 52.0), (30.6, 122.5), 20 * 24)
    assert list(found)[:2] == ["Strait of Hormuz", "Strait of Malacca"]
    assert found["Strait of Hormuz"]["direction"] == "out of the Gulf"
    assert found["Strait of Malacca"]["direction"] == "to East Asia"


def test_suez_is_doubtful_only_when_there_was_time_to_sail_around_africa():
    assert _found((26.0, 52.0), (52.0, 3.5), 45 * 24)["Suez Canal"]["other_way_possible"]
    assert not _found((26.0, 52.0), (52.0, 3.5), 19 * 24)["Suez Canal"]["other_way_possible"]


def test_a_strait_is_doubtful_when_another_way_that_fits_misses_it():
    found = _found((26.0, 52.0), (52.0, 3.5), 45 * 24)  # Around Africa passes neither Suez nor Gibraltar
    assert found["Strait of Gibraltar"]["other_way_possible"]
    assert not found["Strait of Hormuz"]["other_way_possible"]
    assert [ways for p in found.values() for ways in p.get("or_ways", [])] == [["Cape of Good Hope"]]


def test_the_way_around_africa_is_named_also_when_panama_comes_first():
    found = _found((29.0, -90.0), (2.0, 102.0), 45 * 24)
    ways = [way for p in found.values() for way in p.get("or_ways", [])]
    assert any("Panama Canal" in way for way in ways) and any("Cape of Good Hope" in way for way in ways)


def test_no_passage_beside_a_strait_or_when_there_was_too_little_time():
    assert "Strait of Hormuz" not in _found((25.2, 56.6), (30.6, 122.5), 20 * 24)
    assert _found((26.0, 52.0), (30.6, 122.5), 24) == {}


@pytest.mark.asyncio
async def test_journey_shows_a_counted_passage_once_and_estimates_the_rest(monkeypatch):
    track = _track((26.0, 52.0), (30.6, 122.5), 20 * 24)
    hormuz = next(c for c in CHOKEPOINTS.values() if c.name == "Strait of Hormuz")
    counted = SimpleNamespace(chokepoint_id=hormuz.id, inward=False, passed_at=START + timedelta(days=1))
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[list(CHOKEPOINTS.values()), [counted]])
    monkeypatch.setattr(journey_passages, "load_lines", AsyncMock(return_value=LINES))
    steps = [{"kind": "sail", "start_time": track[0].time, "end_time": track[1].time}]

    await journey_passages.add_passages(session, steps, track, (1,), START)

    journey = VesselJourneyResponse(mmsi=1, days=30, steps=steps)
    shown = [(p.name, p.estimated) for p in journey.steps[0].passages]
    assert shown.count(("Strait of Hormuz", False)) == 1 and ("Strait of Hormuz", True) not in shown
    assert ("Strait of Malacca", True) in shown
