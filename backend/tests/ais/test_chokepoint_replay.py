"""The replay of a count: the same passages as the chart, and only their ships."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.api.chokepoints import read_chokepoint_replay
from app.services import chokepoint_replay
from app.services.passage_lines import build_passage_line, side_points

DAY = date(2026, 12, 26)
NOON = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
DOVER = ((1.3, 51.17), (1.66, 50.84))


def _rows(rows):
    result = MagicMock()
    result.all.return_value = rows
    return result


def _position(minutes, longitude):
    return SimpleNamespace(
        mmsi=201, time=NOON + timedelta(minutes=minutes), latitude=51.0, longitude=longitude, speed=12.0, course=None,
        name="SHIP", imo=None, callsign=None, ship_type=80, flag="PA", dwt=None, dwt_source=None, length=None,
        beam=None, tanker_type=None, operational_state=None,
    )


@pytest.fixture
def dover(monkeypatch):
    line = build_passage_line(9, "Dover Strait", DOVER)
    monkeypatch.setattr(chokepoint_replay, "load_lines", AsyncMock(return_value=[line]))
    monkeypatch.setattr(chokepoint_replay, "_load_heard_days", AsyncMock(return_value={9: {DAY}}))
    monkeypatch.setattr(chokepoint_replay, "find_sanctions", AsyncMock(return_value={}))
    chokepoint = SimpleNamespace(
        id=9, name="Dover Strait", passage_line="line", inward_label="into the North Sea", outward_label="out"
    )
    db = AsyncMock()
    db.get.return_value = chokepoint
    return db


async def test_a_day_replays_the_stored_passages_and_only_their_ships(dover):
    passage = SimpleNamespace(_mapping={"mmsi": 201, "passed_at": NOON, "inward": True, "silence_hours": 30.0})
    dover.execute.side_effect = [MagicMock(), _rows([passage]), _rows([_position(-30, 1.3), _position(30, 1.7)])]

    replay = await read_chokepoint_replay(9, DAY, dover)

    assert (replay.start_time, replay.end_time) == (NOON - timedelta(hours=12), NOON + timedelta(hours=12))
    assert [ship.mmsi for ship in replay.vessels] == [201] and len(replay.vessels[0].points) == 2
    assert replay.line[0] == (51.17, 1.3) and not replay.few_heard

    passage_query, position_query = (call.args[0].compile() for call in dover.execute.await_args_list[1:])
    # The same passages as the chart: none after a silence so long that the day is not known
    assert "silence_hours <=" in str(passage_query) and 72.0 in passage_query.params.values()
    # A ship that was silent for 30 hours at the line is read that far before the day
    assert replay.start_time - timedelta(hours=32) in position_query.params.values()
    assert [201] in position_query.params.values()


async def test_without_passages_no_positions_are_read(dover):
    dover.execute.side_effect = [MagicMock(), _rows([])]
    replay = await read_chokepoint_replay(9, DAY - timedelta(days=1), dover)
    assert replay.passages == [] and replay.vessels == [] and replay.few_heard


async def test_unknown_place_and_future_day_are_refused(dover):
    with pytest.raises(HTTPException) as future:
        await read_chokepoint_replay(9, date(2999, 1, 1), dover)
    dover.get.return_value = None
    with pytest.raises(HTTPException) as unknown:
        await read_chokepoint_replay(1, None, dover)
    assert (future.value.status_code, unknown.value.status_code) == (422, 404)


def test_the_labels_stand_on_the_side_that_the_count_calls_in():
    inward, outward = side_points(build_passage_line(9, "Dover Strait", DOVER))
    assert inward[1] > outward[1]  # "Into the North Sea" is the north side
    for name in ("Strait of Gibraltar", "Turkish Straits (Bosporus)"):
        line = build_passage_line(1, name, ((-5.6, 36.0), (-5.6, 35.8)) if "Gib" in name else ((29.0, 41.2), (29.2, 41.2)))
        inward, outward = side_points(line)
        assert inward[0] > outward[0] if "Gib" in name else inward[1] > outward[1]
