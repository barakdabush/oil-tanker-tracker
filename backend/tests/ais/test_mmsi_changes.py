"""A ship that went on under another MMSI is not dark, but only when it is surely the same ship."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import dark_fleet_detector as dfd
from app.services import mmsi_changes
from app.services.mmsi_changes import MmsiChanges, NewMmsi
from app.types.hull import Hull, ShipId

NOW = datetime.now(timezone.utc)
OLD, NEW, THIRD = 613442805, 631010156, 538006223


def _record(hours_silent=30, state="dark"):
    return SimpleNamespace(
        mmsi=OLD, name="BAY GLOBAL", last_seen=NOW - timedelta(hours=hours_silent), last_lat=25.0, last_lon=56.0,
        last_speed=None, last_course=None, operational_state=state, state_reason=None,
    )


def _gap(record):
    return SimpleNamespace(
        mmsi=OLD, gap_start=record.last_seen, gap_end=None, status="extended_dark", silence_reason=None,
        motion_source="none", motion_speed_kn=None, motion_course=None, last_known_lat=25.0, last_known_lon=56.0,
        spoofing_suspected=False,
    )


async def _scan(monkeypatch, record, gap, heard):
    results = [[record], [gap] if gap else []]

    def answer(*_args):
        rows = results.pop(0) if results else []
        return MagicMock(all=MagicMock(return_value=rows), scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=rows))))

    session = MagicMock(execute=AsyncMock(side_effect=answer), commit=AsyncMock())
    context = MagicMock(__aenter__=AsyncMock(return_value=session), __aexit__=AsyncMock(return_value=False))
    monkeypatch.setattr(dfd, "async_session", lambda: context)
    monkeypatch.setattr(dfd, "APP_START_TIME", NOW - timedelta(days=9))
    detector = dfd.DarkFleetDetector()
    detector.refresh_coverage = AsyncMock(return_value=detector._grid)
    detector._mmsi_changes = MagicMock(find=AsyncMock(return_value={OLD: heard} if heard else {}))
    await detector.detect()
    return [call.args[0] for call in session.add.call_args_list]


@pytest.mark.asyncio
async def test_gap_ends_where_the_ship_was_heard_under_its_new_mmsi(monkeypatch):
    record = _record()
    gap = _gap(record)
    heard = NewMmsi(NEW, True, record.last_seen + timedelta(hours=10), 26.0, 57.0)
    await _scan(monkeypatch, record, gap, heard)
    assert (gap.status, gap.gap_end, gap.reappear_lat, gap.silence_reason) == ("resolved", heard.time, 26.0, "changed_mmsi")
    assert gap.distance_jumped_km > 100
    assert (record.operational_state, record.state_reason) == ("out_of_range", "changed_mmsi")


@pytest.mark.asyncio
async def test_no_new_gap_opens_for_a_record_the_ship_no_longer_uses(monkeypatch):
    heard = NewMmsi(NEW, True, NOW - timedelta(hours=20), 26.0, 57.0)
    assert await _scan(monkeypatch, _record(), None, heard) == []
    assert len(await _scan(monkeypatch, _record(), None, None)) == 1  # a ship nobody heard again


@pytest.mark.asyncio
async def test_a_probable_match_stays_dark_with_a_note(monkeypatch):
    record = _record()
    gap = _gap(record)
    await _scan(monkeypatch, record, gap, NewMmsi(NEW, False, NOW, 26.0, 57.0))
    assert (gap.status, gap.gap_end, gap.silence_reason) == ("extended_dark", None, "probably_changed_mmsi")
    assert record.operational_state == "dark"


def _session(*answers):
    def result(rows):
        return MagicMock(
            scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=rows))),
            first=MagicMock(return_value=rows[0] if rows else None),
        )

    return MagicMock(execute=AsyncMock(side_effect=[result(rows) for rows in answers]))


@pytest.mark.asyncio
async def test_a_sure_match_is_preferred_and_not_checked_again(monkeypatch):
    hull = Hull((ShipId(OLD, 1), ShipId(NEW, 1), ShipId(THIRD, 1)), current=None, probable=frozenset({THIRD}))
    monkeypatch.setattr(mmsi_changes, "load_hull", AsyncMock(return_value=hull))
    record, changes = _record(), MmsiChanges()
    first = SimpleNamespace(mmsi=NEW, time=NOW, latitude=26.0, longitude=57.0)
    found = await changes.find(_session([OLD], [first]), [record], NOW)
    assert (found[OLD].mmsi, found[OLD].sure) == (NEW, True)

    later = NOW + timedelta(days=2)
    assert await changes.find(_session(), [record], later) == found  # no query at all
    record.last_seen = later  # the old MMSI is used again
    assert await changes.find(_session([]), [record], later) == {}


@pytest.mark.asyncio
async def test_another_ship_with_the_same_imo_is_not_a_new_mmsi(monkeypatch):
    monkeypatch.setattr(mmsi_changes, "load_hull", AsyncMock(return_value=Hull((ShipId(OLD, None),), current=None)))
    assert await MmsiChanges().find(_session([OLD]), [_record()], NOW) == {}
