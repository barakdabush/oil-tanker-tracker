"""The STS detector's handling of drafts, sanctions and swing when an encounter ends."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import sts_detector as sts_mod
from app.services import draft_sharing, sts_evidence


def _rows(values):
    result = MagicMock()
    result.all.return_value = values
    return result


@pytest.mark.asyncio
async def test_draft_change_compares_reports_before_and_after():
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    end = start + timedelta(hours=60)
    reports = [
        SimpleNamespace(time=start - timedelta(hours=5), draft=11.1),
        SimpleNamespace(time=start + timedelta(hours=30), draft=15.0),  # mid-transfer
        SimpleNamespace(time=end + timedelta(hours=1), draft=20.1),
        SimpleNamespace(time=end + timedelta(hours=2), draft=2.0),  # impossible for a VLCC
    ]
    session = MagicMock()
    session.execute = AsyncMock(return_value=_rows(reports))
    vessel = SimpleNamespace(mmsi=1, length=340.0)

    assert await sts_evidence.draft_change(session, vessel, start, end) == 9.0


@pytest.mark.asyncio
async def test_draft_change_spans_the_draft_scale_fix():
    start = datetime(2026, 12, 1, 2, tzinfo=timezone.utc)
    end = datetime(2026, 12, 2, 20, tzinfo=timezone.utc)
    reports = [
        SimpleNamespace(time=start - timedelta(hours=5), draft=2.16),  # stored ten times too small
        SimpleNamespace(time=end + timedelta(hours=35), draft=14.1),
    ]
    session = MagicMock()
    session.execute = AsyncMock(return_value=_rows(reports))

    assert await sts_evidence.draft_change(session, SimpleNamespace(mmsi=1, length=333.0), start, end) == -7.5


START = datetime(2026, 12, 20, tzinfo=timezone.utc)
HULL = {"length": 250.0, "beam": 44.0}


def _track(mmsi, phases):
    """One fix per half hour; each phase is (first hour, last hour, latitude, draft)."""
    return [
        SimpleNamespace(
            mmsi=mmsi, time=START + timedelta(hours=half / 2), latitude=lat, longitude=33.0, speed=0.0,
            heading=float(half % 360), draft=draft,
        )
        for first, last, lat, draft in phases
        for half in range(first * 2, last * 2)
    ]


async def _changes(monkeypatch, *phases):
    tracks = {mmsi: _track(mmsi, own) for mmsi, own in enumerate(phases, start=1)}
    monkeypatch.setattr(draft_sharing, "load_track", AsyncMock(side_effect=lambda _s, mmsis, *_: tracks[mmsis[0]]))
    vessels = {mmsi: SimpleNamespace(mmsi=mmsi, dwt=150000.0, **HULL) for mmsi in tracks}
    session = MagicMock(get=AsyncMock(side_effect=lambda _m, mmsi: vessels[mmsi]))
    event = SimpleNamespace(
        id=1, meeting_id=None, start_time=START + timedelta(hours=10), end_time=START + timedelta(hours=11),
        vessel_a_draft_change=None, vessel_b_draft_change=None,
    )
    await sts_evidence.assess_event(session, event, vessels[1], vessels[2])
    return [event.vessel_a_draft_change, event.vessel_b_draft_change]


@pytest.mark.asyncio
async def test_draft_changes_cover_the_whole_meeting(monkeypatch):
    # Both reported a lower draft before the recorded hour, so neither filled the other
    changes = await _changes(monkeypatch, [(0, 5, 31.0, 15.0), (5, 14, 31.0, 8.6)], [(0, 4, 31.0, 13.8), (4, 14, 31.0, 11.0)])
    assert changes == [-6.4, -2.8]


@pytest.mark.asyncio
async def test_draft_after_the_next_stop_is_not_from_the_meeting(monkeypatch):
    changes = await _changes(
        monkeypatch, [(0, 14, 31.0, 8.0), (16, 30, 31.3, 14.0)], [(0, 14, 31.0, 12.0), (14, 30, 31.0, 9.0)]
    )
    assert changes == [0.0, -3.0]


def _detector_session(results):
    session = MagicMock()
    session.execute = AsyncMock(side_effect=results)
    session.commit = AsyncMock()

    @asynccontextmanager
    async def factory():
        yield session

    return session, factory


def _ended_encounter(rule):
    start = datetime.now(timezone.utc) - timedelta(hours=5)
    return {
        "vessel_a_mmsi": 1, "vessel_b_mmsi": 2, "start_time": start, "lat": 36.45, "lon": 22.85,
        "distance_from_port_km": 14.0, "rule": rule,
    }


async def _run_scan(monkeypatch, *, rule, sanctioned=False, swing_headings=()):
    """One scan in which the only open encounter has just ended."""
    sts_mod._active_encounters.clear()
    sts_mod._active_encounters[frozenset({1, 2})] = _ended_encounter(rule)
    scalar = MagicMock()
    scalar.scalar_one_or_none.return_value = None
    vessel_result = MagicMock()
    vessel_result.scalar_one_or_none.return_value = SimpleNamespace(mmsi=1)
    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    empty.all.return_value = []
    results = [empty, empty, empty, empty]  # vessels, ports, nearby events, tracks
    results += [vessel_result, vessel_result, scalar, scalar, scalar]  # ships, AIS gaps, dedup
    session, factory = _detector_session(results)
    monkeypatch.setattr(sts_mod, "async_session", factory)
    monkeypatch.setattr(sts_mod, "latest_headings", AsyncMock(return_value={}))
    monkeypatch.setattr(sts_mod, "headings_between", AsyncMock(return_value=list(swing_headings)))
    monkeypatch.setattr(sts_mod, "assess_event", AsyncMock())
    monkeypatch.setattr(sts_mod, "is_surely_sanctioned", AsyncMock(return_value=sanctioned))
    monkeypatch.setattr(sts_mod, "refresh_evidence", AsyncMock(return_value=0))
    await sts_mod.STSDetector().detect()
    return [call.args[0] for call in session.add.call_args_list]


@pytest.mark.asyncio
async def test_sanction_raises_confidence_without_confirming(monkeypatch):
    [plain] = await _run_scan(monkeypatch, rule="contact")
    [flagged] = await _run_scan(monkeypatch, rule="contact", sanctioned=True)

    assert flagged.confidence == pytest.approx(plain.confidence + 0.2)
    assert flagged.sanctioned_vessel is True
    assert flagged.status == plain.status == "detected"


@pytest.mark.asyncio
async def test_anchorage_encounter_at_a_jetty_is_dropped(monkeypatch):
    assert await _run_scan(monkeypatch, rule="anchorage", swing_headings=[90.0, 90.0, 91.0, 90.0]) == []


@pytest.mark.asyncio
async def test_anchorage_encounter_that_swung_is_saved(monkeypatch):
    [saved] = await _run_scan(monkeypatch, rule="anchorage", swing_headings=[10.0, 80.0, 150.0, 220.0])
    assert saved.detection_rule == "anchorage"


def test_held_encounter_rides_through_a_short_gap():
    now = datetime.now(timezone.utc)
    sts_mod._active_encounters.clear()
    sts_mod._active_encounters["large"] = {"held": True, "last_together": now - timedelta(minutes=30)}
    sts_mod._active_encounters["gone"] = {"held": True, "last_together": now - timedelta(minutes=90)}
    sts_mod._active_encounters["small"] = {"held": False, "last_together": now - timedelta(minutes=10)}

    assert sts_mod.pairs_that_ended(set(), now) == {"gone", "small"}
    sts_mod._active_encounters.clear()


def test_only_sustained_contact_enters_the_comparable_series():
    start = datetime.now(timezone.utc)
    encounter = {"rule": "contact", "comparable": False}

    sts_mod.track_contact(encounter, True, start)
    sts_mod.track_contact(encounter, False, start + timedelta(minutes=10))
    sts_mod.track_contact(encounter, True, start + timedelta(minutes=40))
    assert sts_mod.stored_rule(encounter) == "alongside"

    sts_mod.track_contact(encounter, True, start + timedelta(minutes=70))
    assert sts_mod.stored_rule(encounter) == "contact"
