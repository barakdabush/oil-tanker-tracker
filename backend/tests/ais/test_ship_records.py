"""Each ship counts once, under the MMSI heard last."""

from datetime import date, datetime, timedelta, timezone
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models import Vessel
from app.services import hull_identity, ship_records
from app.services.oil_flow_estimator import OilFlowEstimator
from app.services.oil_on_water_estimator import OilOnWaterEstimator
from app.types.hull import Hull, ShipId

NOW = datetime(2026, 12, 24, tzinfo=timezone.utc)
OLD, NEW, THIRD = 613442805, 631010156, 538006223


def _record(mmsi, hours_ago=0.0, **extra):
    return Vessel(mmsi=mmsi, last_seen=NOW - timedelta(hours=hours_ago), **extra)


def _result(rows):
    return MagicMock(all=MagicMock(return_value=rows), scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=rows))))


def _session(records, untracked=()):
    tracked = [record.mmsi for record in records if record.mmsi not in untracked]
    return MagicMock(execute=AsyncMock(side_effect=[_result(records), _result(tracked)]))


async def _find(monkeypatch, records, hulls, untracked=()):
    """``hulls`` lists the MMSIs of each ship, and which of them are only probable."""
    by_mmsi = {record.mmsi: record for record in records}

    async def load_hull(_session, vessel):
        mmsis, probable = next(hull for hull in hulls if vessel.mmsi in hull[0])
        ordered = [vessel.mmsi, *(mmsi for mmsi in mmsis if mmsi != vessel.mmsi)]
        current = max((by_mmsi[mmsi] for mmsi in mmsis), key=lambda record: record.last_seen)
        return Hull(tuple(ShipId(mmsi, 1) for mmsi in ordered), current, probable=frozenset(probable) - {vessel.mmsi})

    monkeypatch.setattr(ship_records, "load_hull", load_hull)
    return await ship_records.find_replaced_records(_session(records, untracked))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, old, hulls, expected",
    [
        ("same", _record(OLD, 700), [((OLD, NEW), ())], {OLD: (NEW, True)}),
        ("both recent", _record(OLD, 1), [((OLD, NEW), ())], {OLD: (NEW, True)}),
        ("retired, no position", _record(OLD, 90, last_lat=None), [((OLD, NEW), ())], {OLD: (NEW, True)}),
        ("probable", _record(OLD, 700), [((OLD, NEW), (OLD, NEW))], {OLD: (NEW, False)}),
        ("different, or no IMO", _record(OLD, 700), [((OLD,), ()), ((NEW,), ())], {}),
    ],
)
async def test_which_records_are_replaced(monkeypatch, case, old, hulls, expected):
    for records in ([old, _record(NEW)], [_record(NEW), old]):
        assert await _find(monkeypatch, records, hulls) == expected, case


@pytest.mark.asyncio
async def test_a_new_record_that_is_not_in_the_counts_yet_replaces_nothing(monkeypatch):
    records, ship = [_record(OLD, 9), _record(NEW, 5), _record(THIRD)], [((OLD, NEW, THIRD), ())]
    assert await _find(monkeypatch, records, ship) == {OLD: (THIRD, True), NEW: (THIRD, True)}
    assert await _find(monkeypatch, records, ship, untracked=[THIRD]) == {OLD: (NEW, True)}


@pytest.mark.asyncio
@pytest.mark.parametrize("hours", list(permutations((9, 5, 0))))
async def test_records_that_do_not_all_match_never_lose_a_ship(monkeypatch, hours):
    """OLD and THIRD are different ships, and NEW fits both. This runs the real hull matching."""
    records = [_record(mmsi, h, length=250.0) for mmsi, h in zip((OLD, NEW, THIRD), hours)]
    identities = [
        SimpleNamespace(mmsi=r.mmsi, imo=9408695, name="", source="ais", first_seen=r.last_seen, last_seen=r.last_seen)
        for r in records
    ]

    async def load_others(_session, mmsis):
        return [record for record in records if record.mmsi in mmsis]

    async def compare(_session, mmsis):
        return "different" if set(mmsis) == {OLD, THIRD} else "same"

    monkeypatch.setattr(hull_identity, "_load_identities", AsyncMock(return_value=identities))
    monkeypatch.setattr(hull_identity, "_load_vessels", load_others)
    monkeypatch.setattr(hull_identity, "_compare_records", compare)
    answers = []
    for rows in permutations(records):
        answers.append(await ship_records.find_replaced_records(_session(list(rows))))
    assert all(answer == answers[0] for answer in answers)
    [replaced] = answers[0].items()  # Only one is left out, so both ships stay counted
    assert {replaced[0], replaced[1].mmsi} != {OLD, THIRD}
    assert replaced[1].mmsi not in answers[0]


@pytest.mark.asyncio
async def test_overlapping_answers_never_make_a_chain(monkeypatch):
    records = [_record(OLD, 9), _record(NEW, 5), _record(THIRD)]

    async def load_hull(_session, vessel):
        mmsis = (OLD, NEW) if vessel.mmsi == OLD else (THIRD, NEW)
        return Hull(tuple(ShipId(mmsi, 1) for mmsi in mmsis), current=None)

    monkeypatch.setattr(ship_records, "load_hull", load_hull)
    for rows in permutations(records):
        assert await ship_records.find_replaced_records(_session(list(rows))) == {NEW: (THIRD, True)}


async def _written(monkeypatch, replaced, marked):
    session = MagicMock(execute=AsyncMock(return_value=_result(marked)), commit=AsyncMock())
    context = MagicMock(__aenter__=AsyncMock(return_value=session), __aexit__=AsyncMock(return_value=False))
    monkeypatch.setattr(ship_records, "async_session", lambda: context)
    monkeypatch.setattr(ship_records, "find_replaced_records", AsyncMock(return_value=replaced))
    await ship_records.mark_replaced_records()
    writes = [call.args[0].compile().params for call in session.execute.await_args_list[1:]]
    return [(p["mmsi_1"], p["superseded_by_mmsi"], p["superseded_surely"]) for p in writes]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, replaced, marked, written",
    [
        ("first run", {OLD: (NEW, True)}, [], [(OLD, NEW, True)]),
        ("nothing changed", {OLD: (NEW, True)}, [(OLD, NEW, True)], []),
        ("now sure", {OLD: (NEW, True)}, [(OLD, NEW, False)], [(OLD, NEW, True)]),
        ("old MMSI heard again", {NEW: (OLD, True)}, [(OLD, NEW, True)], [(OLD, None, None), (NEW, OLD, True)]),
        ("no longer the same ship", {}, [(OLD, NEW, True)], [(OLD, None, None)]),
    ],
)
async def test_only_changed_marks_are_written(monkeypatch, case, replaced, marked, written):
    replaced = {mmsi: ship_records.Replacement(*new) for mmsi, new in replaced.items()}
    assert await _written(monkeypatch, replaced, marked) == written, case


def _tanker(mmsi, hours_ago, superseded_by=None, length=330.0):
    return SimpleNamespace(
        mmsi=mmsi, length=length, beam=60.0 if length else None, dwt=300_000.0 if length else None, draft=21.5,
        own_empty_draft=None, own_full_draft=None, cargo_status="laden", operational_state="in_transit_laden",
        last_seen=NOW - timedelta(hours=hours_ago), eta=None, superseded_by_mmsi=superseded_by,
    )


async def _oil(*rows):
    session = MagicMock(execute=AsyncMock(side_effect=[_result(list(rows)), _result([])]))
    return await OilOnWaterEstimator().compute(session, NOW)


@pytest.mark.asyncio
async def test_oil_of_one_ship_counts_once():
    alone = await _oil(_tanker(NEW, 1))
    both = await _oil(_tanker(OLD, 100, NEW), _tanker(NEW, 1))
    unsized = await _oil(_tanker(OLD, 100, NEW), _tanker(NEW, 1, length=None))
    assert alone.total_bbl == both.total_bbl == unsized.total_bbl > 0
    assert (both.ships_counted, both.ships_superseded) == (1, 1)
    # The new record is not a tracked tanker yet: the old one still stands for the ship
    assert (await _oil(_tanker(OLD, 100, NEW))).ships_counted == 1


@pytest.mark.asyncio
async def test_drafts_under_both_mmsis_make_one_series(monkeypatch):
    from app.services import oil_flow_estimator

    seen = {}
    monkeypatch.setattr(oil_flow_estimator, "estimate_flow", lambda fleet, **_: seen.update({s.mmsi: d for s, d in fleet}))
    day = [date(2026, 12, d) for d in (1, 2, 3)]
    drafts = [
        SimpleNamespace(mmsi=NEW, day=day[1], draft=12.0), SimpleNamespace(mmsi=NEW, day=day[2], draft=12.0),
        SimpleNamespace(mmsi=OLD, day=day[0], draft=20.0), SimpleNamespace(mmsi=OLD, day=day[1], draft=20.0),
    ]
    stock = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    session = MagicMock(execute=AsyncMock(side_effect=[_result([_tanker(OLD, 50, NEW), _tanker(NEW, 1)]), _result(drafts), stock]))
    await OilFlowEstimator().compute(session, NOW)
    assert seen == {NEW: [(day[0], 20.0), (day[1], 12.0), (day[2], 12.0)]}
