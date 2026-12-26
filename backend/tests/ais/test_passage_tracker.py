"""A ship passed a chokepoint only when it was on one side of the line and is now on the other side."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.passage_lines import build_passage_line
from app.services.passage_tracker import PassageTracker
from app.types.chokepoints import ShipPosition

_MIGRATION = Path(__file__).resolve().parents[2] / "migrations/versions/20270112_add_chokepoint_passages.py"
_START = datetime(2026, 12, 14, tzinfo=timezone.utc)


def _chokepoints():
    spec = importlib.util.spec_from_file_location("add_chokepoint_passages", _MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return {c.name: c for c in migration._KNOWN + migration._NEW}


CHOKEPOINTS = _chokepoints()


def _line(name):
    points = tuple(tuple(float(n) for n in pair.split()) for pair in CHOKEPOINTS[name].line.split(","))
    return build_passage_line(1, name, points)


def _passages(name, *track):
    """``track``: (hours since the start, lat, lon)"""
    tracker = PassageTracker([_line(name)])
    return [
        passage
        for hours, lat, lon in track
        for passage in tracker.add(1, ShipPosition(_START + timedelta(hours=hours), lat, lon))
    ]


def test_ships_at_the_panama_anchorages_do_not_count():
    """The old way counted every ship that entered the area: 56 a day, and only 13 went through."""
    assert _passages("Panama Canal", (0, 8.3, -79.5), (3, 8.82, -79.52), (30, 8.84, -79.55), (60, 8.3, -79.5)) == []
    assert _passages("Panama Canal", (0, 9.8, -79.9), (3, 9.45, -79.93), (40, 9.8, -79.9)) == []


def test_a_canal_transit_counts_once_with_its_direction():
    north = _passages("Panama Canal", (0, 8.82, -79.52), (20, 9.03, -79.63), (22, 9.12, -79.80), (25, 9.36, -79.92), (30, 9.8, -79.9))
    assert [p.inward for p in north] == [True]
    assert _START + timedelta(hours=22) < north[0].passed_at < _START + timedelta(hours=25)


def test_a_ship_that_stops_on_the_way_is_not_counted_again():
    """The old way counted the same ship again after 12 hours in the area."""
    track = [(0, 1.8, 102.6), (3, 2.2, 101.9)] + [(3 + 13 * i, 2.21, 101.89) for i in range(1, 6)]
    assert len(_passages("Strait of Malacca", *track)) == 1


def test_turning_back_at_the_line_is_no_passage():
    on_the_line = (1.0, 51.005, 1.485)
    assert _passages("Dover Strait", (0, 50.9, 1.3), on_the_line, (2, 50.9, 1.3)) == []


def test_there_and_back_are_two_passages():
    there_and_back = _passages("Dover Strait", (0, 50.8, 1.1), (3, 51.2, 1.75), (30, 51.2, 1.75), (33, 50.8, 1.1))
    assert [p.inward for p in there_and_back] == [True, False]


def test_a_ship_that_went_silent_in_hormuz_counts():
    """KESHAVA, 17 December: 6.4 hours of silence. The straight line between the two crosses land."""
    (passage,) = _passages("Strait of Hormuz", (0, 26.1954, 56.9399), (6.4, 26.5399, 56.0986))
    assert passage.inward and passage.silence_hours == 6.4


def test_a_ship_in_the_gulf_of_oman_does_not_pass_hormuz():
    assert _passages("Strait of Hormuz", (0, 25.2, 56.5), (10, 25.4, 56.9), (20, 26.2, 56.9), (30, 25.3, 56.6)) == []


def test_impossible_speed_does_not_count():
    assert _passages("Strait of Hormuz", (0, 25.2, 56.5), (0.5, 26.5, 54.0)) == []


def test_a_ship_lost_west_of_gibraltar_counts_when_heard_in_the_channel():
    """667002574: last heard in the strait, next heard off England. A straight line would go over France."""
    (passage,) = _passages("Strait of Gibraltar", (0, 35.98, -5.30), (90, 50.1, -1.4))
    assert not passage.inward
    assert passage.passed_at < _START + timedelta(hours=3)


def test_the_way_through_suez_is_not_gibraltar():
    assert _passages("Strait of Gibraltar", (0, 31.6, 32.4), (30, 29.0, 32.8)) == []


def test_after_a_long_silence_nobody_knows_which_way_into_the_baltic():
    assert _passages("Great Belt", (0, 57.0, 11.3), (20, 54.5, 11.5)) == []


@pytest.mark.parametrize(
    "name, inside, outside",
    [
        ("Strait of Hormuz", (26.5, 55.8), (26.2, 56.9)),
        ("Strait of Malacca", (1.7, 102.6), (2.4, 101.7)),
        ("Suez Canal", (30.95, 32.31), (30.4, 32.36)),
        ("Bab el-Mandeb", (12.9, 43.2), (12.3, 43.6)),
        ("Turkish Straits (Bosporus)", (41.25, 29.13), (40.9, 28.95)),
        ("Great Belt", (55.1, 11.05), (55.6, 10.85)),
        ("Oresund", (55.3, 12.7), (55.6, 12.7)),
        ("Cape of Good Hope", (-35.0, 19.5), (-34.8, 18.4)),
        ("Panama Canal", (9.35, -79.92), (8.85, -79.5)),
        ("Dover Strait", (51.2, 1.75), (50.8, 1.1)),
        ("Strait of Gibraltar", (36.0, -5.2), (35.93, -5.8)),
        ("Korea Strait", (35.0, 130.0), (33.8, 128.9)),
        ("Taiwan Strait", (25.7, 120.8), (24.7, 119.9)),
        ("Bohai Strait", (38.4, 120.6), (38.2, 121.4)),
        ("Luzon Strait", (20.8, 120.9), (20.9, 122.3)),
        ("Yucatan Channel", (22.0, -86.2), (21.2, -85.5)),
        ("Sunda Strait", (-5.7, 106.0), (-6.0, 105.7)),
        ("Lombok Strait", (-8.2, 115.9), (-8.6, 115.85)),
        ("Makassar Strait", (1.0, 119.7), (0.3, 119.0)),
        ("Mindoro Strait", (12.6, 120.4), (12.0, 120.8)),
        ("Tsugaru Strait", (41.2, 140.1), (41.4, 140.5)),
    ],
)
def test_the_side_names_fit_the_line(name, inside, outside):
    assert [p.inward for p in _passages(name, (0, *outside), (6, *inside))] == [True]
    assert [p.inward for p in _passages(name, (0, *inside), (6, *outside))] == [False]


def test_every_line_has_a_side_test():
    assert len(CHOKEPOINTS) == 21
