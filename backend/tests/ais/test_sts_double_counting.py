"""Repeat meetings of one pair are one event, and one draft change is never counted twice."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import draft_sharing, sts_evidence, sts_meetings
from app.services.draft_sharing import MeetingBook
from app.services.sts_event_filter import _join_meetings
from app.services.sts_meetings import ShipLinks, combine_recordings, join_repeat_meetings
from app.utils.sts_rejoin import stayed_together

START = datetime(2026, 12, 10, tzinfo=timezone.utc)
MOTHER, FIRST, SECOND = 1, 2, 3


def _at(hours):
    return START + timedelta(hours=hours)


def _track(first, last, *, lat=31.0, drafts=((0, 10.0),), mmsi=1, step=0.5):
    """One fix per half hour. ``drafts`` lists (from hour, draft); ``lat`` may depend on the hour."""
    hours = [first + step * i for i in range(int((last - first) / step) + 1)]
    return [
        SimpleNamespace(
            mmsi=mmsi, time=_at(h), latitude=lat(h) if callable(lat) else lat, longitude=33.0, speed=0.0,
            heading=float(h * 7 % 360), draft=[d for since, d in drafts if h >= since][-1],
        )
        for h in hours
    ]


# ─── Joining ───────────────────────────────────────────────────────────────────


def test_a_pair_that_stayed_side_by_side_is_one_meeting():
    assert stayed_together(_track(0, 40), _track(0, 40), _at(2), _at(35))


def test_ships_that_moved_together_stay_one_meeting():
    drifting = _track(0, 12, lat=lambda h: 31.0 + h * 0.01)
    assert stayed_together(drifting, drifting, _at(1), _at(11))


def test_a_ship_that_left_and_came_back_starts_a_new_meeting():
    trip = _track(0, 12, lat=lambda h: 31.5 if 4 <= h <= 6 else 31.0)
    assert not stayed_together(_track(0, 12), trip, _at(1), _at(11))


def test_a_long_break_or_a_long_silence_is_never_joined():
    assert not stayed_together(_track(0, 50), _track(0, 50), _at(1), _at(38))
    assert not stayed_together([], [], _at(0), _at(25))
    assert stayed_together([], [], _at(0), _at(20))


def _row(a, b, start, end, meeting_id=None, status="detected", **values):
    fields = {
        "lat": 31.0, "lon": 33.0, "distance_from_port_km": 40.0, "confidence": 0.5, "sanctioned_vessel": None,
        "vessel_a_draft_change": None, "vessel_b_draft_change": None, "estimated_volume_barrels": None,
        "cargo_transfer": None, "cargo_from_mmsi": None, "draft_basis": None, "draft_shared_mmsi": None, **values,
    }
    return SimpleNamespace(
        id=uuid.uuid4(), vessel_a_mmsi=a, vessel_b_mmsi=b, start_time=_at(start), end_time=_at(end), status=status,
        meeting_id=meeting_id, **fields,
    )


async def _joins(monkeypatch, rows, links=ShipLinks({}), together=True):
    check = AsyncMock(return_value=together)
    monkeypatch.setattr(sts_meetings, "load_ship_links", AsyncMock(return_value=links))
    monkeypatch.setattr(sts_meetings, "_were_together", check)
    session = MagicMock(execute=AsyncMock(return_value=MagicMock(all=MagicMock(return_value=rows))))
    return await join_repeat_meetings(session), check


@pytest.mark.asyncio
async def test_only_repeat_meetings_of_one_pair_are_compared(monkeypatch):
    joined, check = await _joins(monkeypatch, [_row(1, 2, 0, 2), _row(1, 3, 4, 5), _row(2, 1, 8, 9)])
    assert joined == check.await_count == 1

    joined, check = await _joins(monkeypatch, [_row(1, 2, 0, 2), _row(1, 2, 50, 51)])
    assert joined == check.await_count == 0

    joined, _ = await _joins(monkeypatch, [_row(1, 2, 0, 2), _row(1, 2, 8, 9)], together=False)
    assert joined == 0


@pytest.mark.asyncio
async def test_a_new_mmsi_is_the_same_ship_only_when_surely_linked(monkeypatch):
    rows = [_row(1, 2, 0, 2), _row(1, 22, 8, 9)]
    assert (await _joins(monkeypatch, rows))[0] == 0
    assert (await _joins(monkeypatch, rows, links=ShipLinks({2: 22})))[0] == 1


@pytest.mark.asyncio
async def test_the_list_shows_one_event_with_every_meeting_time(monkeypatch):
    first = _row(1, 2, 0, 2, estimated_volume_barrels=500.0)
    first.meeting_id = first.id
    second = _row(1, 2, 8, 9, meeting_id=first.id, status="confirmed")
    other = _row(1, 3, 20, 22)
    _store(monkeypatch, [first, second])
    listed = [combine_recordings(row.id, [row]) for row in (other, second, first)]

    apart, whole = await _join_meetings(MagicMock(), listed, _at(-24), None)
    assert apart.id == other.id
    assert (whole.id, whole.start_time, whole.end_time) == (first.id, _at(0), _at(9))
    assert (whole.status, whole.estimated_volume_barrels) == ("confirmed", 500.0)
    assert [m.start_time for m in whole.meetings] == [_at(0), _at(8)]
    # It began before the period, so it belongs to an earlier one
    assert [e.id for e in await _join_meetings(MagicMock(), listed[:2], _at(4), None)] == [other.id]


def _store(monkeypatch, checked, links=ShipLinks({})):
    """The rows of checked events that the database would return."""
    groups = {}
    for row in checked:
        groups.setdefault(row.meeting_id, []).append(row)
    monkeypatch.setattr(sts_meetings, "load_ship_links", AsyncMock(return_value=links))
    monkeypatch.setattr(sts_meetings, "load_earlier_events", AsyncMock(return_value=set(groups)))
    monkeypatch.setattr(sts_meetings, "load_recordings", AsyncMock(return_value=groups))


def _checked(a, b, start, end, **values):
    row = _row(a, b, start, end, **values)
    row.meeting_id = row.id
    return row


def _open(a, b, start):
    row = _row(a, b, start, start, status="ongoing")
    row.end_time = None
    return row


async def _listed(monkeypatch, checked, unchecked=(), links=ShipLinks({}), since=-500):
    _store(monkeypatch, checked, links)
    rows = [combine_recordings(row.id, [row]) for row in (*checked, *unchecked)]
    return await _join_meetings(MagicMock(), rows, _at(since), None)


@pytest.mark.asyncio
async def test_a_meeting_that_resumed_is_one_ongoing_event_before_it_is_checked(monkeypatch):
    first = _checked(1, 2, 0, 7)
    [event] = await _listed(monkeypatch, [first], [_open(2, 1, 9)])
    assert (event.id, event.start_time, event.end_time, event.status) == (first.id, _at(0), None, "ongoing")
    assert len(event.meetings) == 2


@pytest.mark.asyncio
async def test_a_recording_that_just_ended_belongs_to_the_latest_event_of_the_pair(monkeypatch):
    first = _checked(1, 2, 0, 7)
    [event] = await _listed(monkeypatch, [first], [_row(1, 2, 9, 11)])
    assert (event.id, event.end_time) == (first.id, _at(11))

    # Also after a sure change of MMSI, and never when the change is not sure
    assert len(await _listed(monkeypatch, [first], [_row(1, 22, 9, 11)], links=ShipLinks({2: 22}))) == 1
    assert len(await _listed(monkeypatch, [first], [_row(1, 22, 9, 11)])) == 2


@pytest.mark.asyncio
async def test_a_real_separate_meeting_stays_separate(monkeypatch):
    first = _checked(1, 2, 0, 7)
    assert len(await _listed(monkeypatch, [first, _checked(1, 2, 12, 14)])) == 2  # checked: they had sailed apart
    assert len(await _listed(monkeypatch, [first], [_open(1, 2, 7 + 37)])) == 2  # too long a break to be one meeting


@pytest.mark.asyncio
async def test_a_resumed_meeting_from_before_the_period_is_not_listed_again(monkeypatch):
    first = _checked(1, 2, 0, 30)
    _store(monkeypatch, [first])
    resumed = combine_recordings(first.id, [_open(1, 2, 32)])
    assert await _join_meetings(MagicMock(), [resumed], _at(5), None) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [0, 1, 2])
async def test_every_id_of_a_meeting_leads_to_the_joined_event(monkeypatch, asked):
    first = _checked(1, 2, 0, 2)
    rows = [first, _row(1, 2, 8, 9, meeting_id=first.id), _open(1, 2, 12)]
    monkeypatch.setattr(sts_meetings, "load_ship_links", AsyncMock(return_value=ShipLinks({})))
    found = MagicMock()
    found.scalars.return_value.all.return_value = rows
    session = MagicMock(get=AsyncMock(return_value=rows[asked]), execute=AsyncMock(return_value=found))
    event = await sts_meetings.load_joined_event(session, rows[asked].id)
    assert (event.id, event.end_time, len(event.meetings)) == (first.id, None, 3)


# ─── Draft changes that cover several meetings ─────────────────────────────────


def _ship(mmsi, dwt=150_000.0):
    return SimpleNamespace(mmsi=mmsi, length=270.0, beam=48.0, dwt=dwt)


async def _assess(monkeypatch, drafts, *, dwt=None, second_start=20):
    """MOTHER met FIRST (hours 0-10), then SECOND (10 hours). ``drafts`` holds each ship's drafts over time."""
    tracks = {mmsi: _track(-10, 60, drafts=own, mmsi=mmsi) for mmsi, own in drafts.items()}
    monkeypatch.setattr(draft_sharing, "load_track", AsyncMock(side_effect=lambda _s, mmsis, *_: tracks[mmsis[0]]))
    # The recorded hours are exact here; widening them is tested in test_sts_evidence
    monkeypatch.setattr(draft_sharing, "full_meeting", lambda start, end, *_: (start, end))
    ships = {mmsi: _ship(mmsi, (dwt or {}).get(mmsi, 150_000.0)) for mmsi in drafts}
    session = MagicMock(get=AsyncMock(side_effect=lambda _m, mmsi: ships[mmsi]))
    events = [_row(MOTHER, FIRST, 0, 10), _row(MOTHER, SECOND, second_start, second_start + 10)]
    book = MeetingBook(events, ShipLinks({}))
    for event in events:
        await sts_evidence.assess_event(session, event, ships[MOTHER], ships[event.vessel_b_mmsi], book)
    return events


@pytest.mark.asyncio
async def test_one_draft_update_is_divided_by_what_the_partners_report(monkeypatch):
    one, two = await _assess(monkeypatch, {
        MOTHER: ((-10, 18.0), (31, 10.0)), FIRST: ((-10, 8.0), (11, 14.0)), SECOND: ((-10, 8.0), (31, 10.0)),
    })
    assert one.draft_basis == two.draft_basis == "split"
    assert one.draft_shared_mmsi == two.draft_shared_mmsi == MOTHER
    assert (one.vessel_a_draft_change, two.vessel_a_draft_change) == (-6.0, -2.0)
    assert one.cargo_transfer == two.cargo_transfer == "confirmed"
    assert one.estimated_volume_barrels == pytest.approx(3 * two.estimated_volume_barrels, rel=0.001)


@pytest.mark.asyncio
async def test_no_amount_when_the_parts_are_unknown(monkeypatch):
    one, two = await _assess(monkeypatch, {
        MOTHER: ((-10, 18.0), (31, 10.0)), FIRST: ((-10, 8.0), (11, 14.0)), SECOND: ((-10, 8.0),),
    })
    assert (two.draft_basis, two.draft_shared_mmsi, two.estimated_volume_barrels) == ("shared", MOTHER, None)
    assert (two.cargo_transfer, two.cargo_from_mmsi) == ("possible", MOTHER)
    # The first partner's own draft still shows how much it took
    assert one.draft_basis == "split" and one.estimated_volume_barrels > 0


@pytest.mark.asyncio
async def test_an_update_after_each_meeting_needs_no_split(monkeypatch):
    one, two = await _assess(monkeypatch, {
        MOTHER: ((-10, 18.0), (12, 13.0), (31, 10.0)), FIRST: ((-10, 8.0),), SECOND: ((-10, 8.0),),
    })
    assert (one.vessel_a_draft_change, two.vessel_a_draft_change) == (-5.0, -3.0)
    assert (one.draft_basis, two.draft_basis) == ("own", "own")


@pytest.mark.asyncio
async def test_a_fuel_barge_does_not_share_the_draft_change(monkeypatch):
    one, _ = await _assess(
        monkeypatch,
        {MOTHER: ((-10, 18.0), (31, 10.0)), FIRST: ((-10, 8.0), (11, 14.0)), SECOND: ((-10, 5.0),)},
        dwt={SECOND: 5_000.0},
    )
    assert (one.vessel_a_draft_change, one.draft_basis) == (-8.0, "own")


@pytest.mark.asyncio
async def test_an_event_assessed_without_the_other_meetings_is_looked_at_again(monkeypatch):
    monkeypatch.setattr(draft_sharing, "load_track", AsyncMock(return_value=[]))
    event = _row(MOTHER, FIRST, 0, 10)
    session = MagicMock(get=AsyncMock(side_effect=lambda _m, mmsi: _ship(mmsi)))
    await sts_evidence.assess_event(session, event, _ship(MOTHER), _ship(FIRST))
    assert event.draft_basis is None
