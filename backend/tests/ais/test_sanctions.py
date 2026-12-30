"""A listing follows a ship to its other MMSIs, and only as surely as the records are joined."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api import vessels as vessels_api
from app.models import Vessel
from app.services import sanctions
from app.types.hull import Hull, OtherIdentity, ShipId

IMO, OTHER_IMO = 9408695, 9223887
OLD, NEW = 613442805, 631010156


def _list(*rows):
    """The US list as (imo, mmsi) pairs."""
    result = MagicMock()
    result.all.return_value = [("US", imo, mmsi, "BAY GLOBAL", "IRAN] [SDGT", "3EAB7", None, None) for imo, mmsi in rows]
    return MagicMock(execute=AsyncMock(return_value=result))


PAST = (OtherIdentity(OLD, "BAY GLOBAL", None, None, None, False, "ais"),)


def _ship(mmsi=NEW, imo=None, name="BAY GLOBAL", callsign=None):
    return sanctions.ShipDetails(mmsi, imo, name, callsign)


def _hull(*mmsis, imo=IMO, probable=()):
    return Hull(tuple(ShipId(mmsi, imo) for mmsi in mmsis), current=None, others=PAST, probable=frozenset(probable))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, own_imo, hull, listed, expected",
    [
        ("own IMO", IMO, _hull(NEW), (IMO, None), (True, "imo", None)),
        ("own MMSI", None, _hull(NEW, imo=None), (None, NEW), (True, "mmsi", None)),
        ("listed under the old MMSI", IMO, _hull(NEW, OLD), (None, OLD), (True, "mmsi", OLD)),
        ("our record lost its IMO", None, _hull(NEW, OLD), (IMO, None), (True, "imo", OLD)),
        ("IMO it sent before", None, _hull(NEW), (IMO, None), (True, "imo", None)),
        ("probable", IMO, _hull(NEW, OLD, probable=[OLD]), (None, OLD), (False, "mmsi", OLD)),
        ("probable, by IMO", None, _hull(NEW, OLD, probable=[OLD]), (IMO, None), (False, "imo", OLD)),
        ("different ship", IMO, _hull(NEW), (None, OLD), None),
        ("faked IMO", None, _hull(NEW, imo=None), (IMO, None), None),
        ("another MMSI, reused", IMO, _hull(NEW, OLD), (OTHER_IMO, OLD), None),
        ("own MMSI, listing without IMO", IMO, _hull(NEW), (None, NEW), (True, "mmsi", None)),
        ("own MMSI, ship without IMO", None, _hull(NEW, imo=None), (OTHER_IMO, NEW), (True, "mmsi", None)),
        ("no IMO", None, _hull(NEW, imo=None), (None, OLD), None),
    ],
)
async def test_what_carries_a_listing(case, own_imo, hull, listed, expected):
    match = await sanctions.find_hull_sanction(_list(listed), _ship(imo=own_imo), hull)
    assert (match and (match.certain, match.matched_on, match.same_ship_mmsi)) == expected, case
    if match:
        assert (match.program, match.listed_name) == ("IRAN · SDGT", "BAY GLOBAL")


@pytest.mark.asyncio
async def test_many_ships_take_one_query_and_a_direct_listing_wins(monkeypatch):
    possible = sanctions._match(sanctions._Listing("US", "BAY GLOBAL", "IRAN", IMO), "imo", IMO, OLD, certain=False)
    checked = sanctions._Checked(None, {"US": possible})
    monkeypatch.setattr(sanctions, "_checked", {5: checked, 3: checked})
    session = _list((None, NEW))
    found = await sanctions.find_sanctions(session, [_ship(), _ship(3), _ship(4)])
    assert {mmsi: match.certain for mmsi, match in found.items()} == {NEW: True, 3: False}
    assert session.execute.await_count == 1


def test_a_possible_listing_is_not_shown_as_sanctioned():
    listing = sanctions._Listing("US", "BAY GLOBAL", "IRAN", IMO)
    vessel = Vessel(mmsi=NEW)
    possible = vessels_api._to_vessel_response(vessel, sanctions._match(listing, "imo", IMO, OLD, certain=False))
    assert (possible.is_sanctioned, possible.sanctions_program, possible.sanction.same_ship_mmsi) == (False, None, OLD)
    certain = vessels_api._to_vessel_response(vessel, sanctions._match(listing, "imo", IMO, OLD))
    assert (certain.is_sanctioned, certain.sanctions_program) == (True, "IRAN")


T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _db(periods, track=()):
    """Answers in the order asked: the list, what the MMSI sent as (imo, first day, last day), its positions."""
    answers = [
        [("US", OTHER_IMO, NEW, "LISTED", "IRAN", None, None, None)],
        [(imo, T0 + timedelta(days=first), T0 + timedelta(days=last)) for imo, first, last in periods],
        [(lat, 60.0, T0 + timedelta(hours=hour)) for hour, lat in track],
    ]
    return MagicMock(execute=AsyncMock(side_effect=[MagicMock(all=MagicMock(return_value=rows)) for rows in answers]))


SAILING, JUMPING = [(h, 10 + h / 10) for h in range(4)], [(h, 10 + 40 * (h % 2)) for h in range(4)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, periods, track, possible",
    [
        ("reused: never sent the listed IMO", [(IMO, 0, 20)], [], False),
        ("reused: the listed ship was heard months before", [(OTHER_IMO, -300, -200), (IMO, 0, 20)], [], False),
        ("changed its IMO within days", [(OTHER_IMO, -20, 0), (IMO, 1, 20)], SAILING, True),
        ("changes it back and forth", [(OTHER_IMO, -20, 10), (IMO, 1, 20)], SAILING, True),
        ("two ships send one MMSI", [(OTHER_IMO, -20, 0), (IMO, 1, 20)], JUMPING, False),
    ],
)
async def test_listed_mmsi_with_another_imo(case, periods, track, possible):
    match = await sanctions.find_hull_sanction(_db(periods, track), _ship(imo=IMO), _hull(NEW))
    if possible:
        assert (match.certain, match.matched_on, match.matched_number) == (False, "imo", OTHER_IMO), case
    else:
        assert match is None, case


@pytest.mark.asyncio
async def test_many_ships_refuse_a_reused_mmsi_too(monkeypatch):
    monkeypatch.setattr(sanctions, "_checked", {})
    assert not await sanctions.find_sanctions(_list((OTHER_IMO, NEW)), [_ship(imo=IMO)])
    assert await sanctions.find_sanctions(_list((OTHER_IMO, NEW)), [_ship()])
    monkeypatch.setattr(sanctions, "_checked", {NEW: sanctions._Checked(None, {"US": None})})  # its IMO is known from what it sent before
    assert not await sanctions.find_sanctions(_list((OTHER_IMO, NEW)), [_ship()])
    assert sanctions.refused_mmsis() == [NEW]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ship, listed_imo, expected",
    [
        (_ship(name="M/T Bay  Global"), OTHER_IMO, (True, "name")),
        (_ship(name="TASSOS", callsign="3EAB7@ "), OTHER_IMO, (True, "callsign")),
        (_ship(name="TASSOS", callsign="9HXX"), OTHER_IMO, (False, None)),
        (_ship(name=None), OTHER_IMO, (False, None)),
        (_ship(imo=IMO, name="TASSOS"), None, (False, None)),
        (_ship(imo=IMO, name="TASSOS"), IMO, (True, "imo")),
    ],
)
async def test_a_match_by_mmsi_needs_something_that_confirms_it(monkeypatch, ship, listed_imo, expected):
    monkeypatch.setattr(sanctions, "_checked", {})
    in_list = (await sanctions.find_sanctions(_list((listed_imo, NEW)), [ship]))[NEW]
    in_popup = await sanctions.find_hull_sanction(_list((listed_imo, NEW)), ship, _hull(NEW, imo=ship.imo))
    assert in_list == in_popup
    assert (in_list.certain, in_list.confirmed_by) == expected


@pytest.mark.asyncio
async def test_an_old_mmsi_listed_under_a_name_this_ship_never_had_is_not_certain():
    never_had = Hull((ShipId(NEW, IMO), ShipId(OLD, IMO)), current=None)
    match = await sanctions.find_hull_sanction(_list((None, OLD)), _ship(imo=IMO), never_had)
    assert (match.certain, match.same_ship_mmsi, match.confirmed_by) == (False, OLD, None)
