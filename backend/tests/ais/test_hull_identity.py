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


async def _hull(monkeypatch, vessel, rows, records, match="same"):
    monkeypatch.setattr(hull_identity, "_load_identities", AsyncMock(return_value=rows))
    monkeypatch.setattr(hull_identity, "_compare_records", AsyncMock(return_value=match))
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
    assert (await _hull(monkeypatch, vessel, ROWS, [_vessel(OLD)], match="different")).mmsis == (NEW,)


@pytest.mark.asyncio
async def test_a_borrowed_imo_is_not_trusted(monkeypatch):
    impostor = _vessel(OLD)  # its IMO was cleared: another ship is heard elsewhere with it
    hull = await _hull(monkeypatch, impostor, ROWS, [_vessel(NEW, imo=IMO)], match="different")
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


@pytest.mark.parametrize(
    "fixes, match",
    [
        ([_fix(OLD, 0, 10.0), _fix(OLD, 1, 10.2), _fix(NEW, 5, 11.0), _fix(NEW, 6, 11.2)], "same"),
        ([_fix(OLD, 0, 10.0), _fix(NEW, 5, 40.0)], "different"),  # 3,300 km in five hours
        ([_fix(OLD, 0, 10.0), _fix(NEW, 31 * 24, 40.0)], "probable"),
        ([_fix(OLD, 0, 10.0)], "probable"),  # nothing to check
        # Both active at once: in the same place, then 220 km apart, which each hop alone would allow
        ([_fix(m, h * 6 + 3 * (m == NEW), 10.0) for h in range(4) for m in (OLD, NEW)], "same"),
        ([_fix(m, h * 12 + 6 * (m == NEW), 10.0 + 2 * (m == NEW)) for h in range(4) for m in (OLD, NEW)], "different"),
    ],
)
def test_positions_decide_whether_two_mmsis_are_one_ship(fixes, match):
    assert hull_identity.compare_tracks(fixes) == match


@pytest.mark.asyncio
async def test_join_after_a_long_silence_is_marked_probable(monkeypatch):
    hull = await _hull(monkeypatch, _vessel(NEW, imo=IMO), ROWS, [_vessel(OLD)], match="probable")
    assert (hull.mmsis, hull.probable, hull.others[0].probable) == ((NEW, OLD), {OLD}, True)


@pytest.mark.asyncio
async def test_two_records_that_exclude_each_other_are_not_both_joined(monkeypatch):
    third = 538006223
    rows = [*ROWS, _row(third, IMO, "FRONT BALDER", 0, 15)]
    monkeypatch.setattr(hull_identity, "_load_identities", AsyncMock(return_value=rows))
    compare = AsyncMock(side_effect=lambda _s, mmsis: "same" if NEW in mmsis else "different")
    monkeypatch.setattr(hull_identity, "_compare_records", compare)
    found = MagicMock()
    found.scalars.return_value.all.return_value = [_vessel(OLD, last=10), _vessel(third, last=15)]
    hull = await hull_identity.load_hull(MagicMock(execute=AsyncMock(return_value=found)), _vessel(NEW, imo=IMO))
    assert hull.mmsis == (NEW, third)


@pytest.mark.asyncio
@pytest.mark.parametrize("apart, hulls", [((), [{OLD, NEW, 538006223}]), ((OLD, 538006223), [{OLD}, {NEW, 538006223}])])
async def test_every_record_of_a_ship_gives_the_same_answer(monkeypatch, apart, hulls):
    """OLD to NEW took too long to check, but the third record links them."""
    third = 538006223
    rows = [*ROWS, _row(third, IMO, "FRONT BALDER", 9, 15)]
    vessels = [_vessel(OLD, last=10), _vessel(third, last=15), _vessel(NEW, last=20)]

    def compare(_session, mmsis):
        return "different" if set(mmsis) == set(apart) else "same" if third in mmsis else "probable"

    monkeypatch.setattr(hull_identity, "_load_identities", AsyncMock(return_value=rows))
    monkeypatch.setattr(hull_identity, "_compare_records", AsyncMock(side_effect=compare))
    for vessel in vessels:
        found = MagicMock()
        found.scalars.return_value.all.return_value = [other for other in vessels if other is not vessel]
        hull = await hull_identity.load_hull(MagicMock(execute=AsyncMock(return_value=found)), vessel)
        assert set(hull.mmsis) == next(mmsis for mmsis in hulls if vessel.mmsi in mmsis)
        assert not hull.probable


@pytest.mark.asyncio
async def test_without_an_imo_nothing_is_joined(monkeypatch):
    rows = [_row(NEW, 0, "TASSOS", 11, 20)]
    hull = await _hull(monkeypatch, _vessel(NEW), rows, [_vessel(OLD, "TASSOS")])
    assert (hull.mmsis, hull.others) == ((NEW,), ())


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
