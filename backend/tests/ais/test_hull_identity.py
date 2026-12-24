"""Records of one ship are joined by its IMO number, and only when they could be one ship."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import hull_identity, identity_log

IMO, OTHER_IMO = 9408695, 9223887
OLD, NEW = 613442805, 631010156
DAY = timedelta(days=1)
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _row(mmsi, imo, name, first, last, source="ais"):
    return SimpleNamespace(source=source, mmsi=mmsi, imo=imo, name=name, first_seen=T0 + first * DAY, last_seen=T0 + last * DAY)


def _vessel(mmsi, name="TASSOS", imo=None, length=275.0, last=20):
    return SimpleNamespace(mmsi=mmsi, name=name, imo=imo, length=length, last_seen=T0 + last * DAY)


def _fix(mmsi, hour, lat):
    return SimpleNamespace(mmsi=mmsi, time=T0 + timedelta(hours=hour), latitude=lat, longitude=30.0)


async def _hull(monkeypatch, vessel, rows, records, one_ship=True):
    monkeypatch.setattr(hull_identity, "_load_identities", AsyncMock(return_value=rows))
    monkeypatch.setattr(hull_identity, "_heard_as_one_ship", AsyncMock(return_value=one_ship))
    found = MagicMock()
    found.scalars.return_value.all.return_value = records
    return await hull_identity.load_hull(MagicMock(execute=AsyncMock(return_value=found)), vessel)


ROWS = [_row(OLD, IMO, "BAY GLOBAL", 0, 10), _row(NEW, IMO, "TASSOS", 11, 20)]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked, newer", [(NEW, False), (OLD, True)])
async def test_old_and_new_identity_are_one_ship(monkeypatch, asked, newer):
    vessels = {OLD: _vessel(OLD, "BAY GLOBAL", last=10), NEW: _vessel(NEW, imo=IMO)}
    vessel = vessels.pop(asked)
    hull = await _hull(monkeypatch, vessel, ROWS, list(vessels.values()))

    assert (hull.mmsis[0], set(hull.mmsis), hull.imo, hull.current.mmsi) == (asked, {OLD, NEW}, IMO, NEW)
    [other] = hull.others
    assert (other.mmsi, other.flag, other.newer) == (OLD if asked == NEW else NEW, "CM" if asked == NEW else "GQ", newer)


@pytest.mark.asyncio
async def test_record_of_another_size_or_place_is_not_joined(monkeypatch):
    vessel = _vessel(NEW, imo=IMO)
    assert (await _hull(monkeypatch, vessel, ROWS, [_vessel(OLD, length=180.0)])).mmsis == (NEW,)
    assert (await _hull(monkeypatch, vessel, ROWS, [_vessel(OLD)], one_ship=False)).mmsis == (NEW,)


@pytest.mark.asyncio
async def test_a_borrowed_imo_is_not_trusted(monkeypatch):
    impostor = _vessel(OLD)  # its IMO was cleared: another ship is heard elsewhere with it
    hull = await _hull(monkeypatch, impostor, ROWS, [_vessel(NEW, imo=IMO)], one_ship=False)
    assert (hull.mmsis, hull.imo) == ((OLD,), None)


@pytest.mark.asyncio
async def test_an_mmsi_that_moved_to_another_hull_is_not_joined(monkeypatch):
    rows = [*ROWS, _row(OLD, OTHER_IMO, "CRYSTAL", 12, 20)]
    session_records = [_vessel(OLD)]
    hull = await _hull(monkeypatch, _vessel(NEW, imo=IMO), rows, session_records)
    assert hull.mmsis == (NEW,)


@pytest.mark.asyncio
async def test_identity_known_only_elsewhere_is_listed_but_adds_no_positions(monkeypatch):
    rows = [*ROWS, _row(538006223, IMO, "FRONT BALDER", -900, -300, "gfw"), _row(NEW, IMO, "TASSOS", 11, 19, "gfw")]
    hull = await _hull(monkeypatch, _vessel(NEW, imo=IMO), rows, [_vessel(OLD)])
    assert hull.mmsis == (NEW, OLD)
    assert [(o.name, o.flag, o.source) for o in hull.others] == [("BAY GLOBAL", "CM", "ais"), ("FRONT BALDER", "MH", "gfw")]


def test_two_places_at_once_is_not_one_track():
    same_route = [_fix(OLD, 0, 10.0), _fix(OLD, 1, 10.2), _fix(NEW, 5, 11.0), _fix(NEW, 6, 11.2)]
    assert hull_identity.one_track(same_route)
    assert not hull_identity.one_track([_fix(m, h + (m == NEW) / 2, 10.0 if m == OLD else 50.0) for h in range(4) for m in (OLD, NEW)])


def test_new_name_on_the_same_mmsi_is_listed_but_a_garbled_one_is_not():
    rows = [_row(NEW, IMO, "TASSOS", 5, 20), _row(NEW, 0, "BAY GLOBAL", 0, 5), _row(NEW, IMO, "TA$S0", 7, 7)]
    assert [o.name for o in hull_identity.other_identities(_vessel(NEW), rows)] == ["BAY GLOBAL"]


class _Session:
    def __init__(self, fails=False):
        self.execute = AsyncMock(side_effect=RuntimeError("down") if fails else None)
        self.commit = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


@pytest.mark.asyncio
async def test_identities_are_written_once_an_hour_and_survive_a_failure(monkeypatch):
    monkeypatch.setattr(identity_log, "_pending", {})
    monkeypatch.setattr(identity_log, "_written", {})

    async def save(minute, fails=False):
        now = T0 + timedelta(minutes=minute)
        identity_log.note_identity(NEW, IMO, " TASSOS ", now)
        return await identity_log.flush_identities(lambda: _Session(fails), now)

    assert [await save(0, fails=True), await save(1), await save(30), await save(62)] == [0, 1, 0, 1]
    identity_log.note_identity(990000001, IMO, "TASSOS", T0)  # our own stand-in number
    identity_log.note_identity(NEW, 1234, None, T0)  # nothing usable
    assert not identity_log._pending
