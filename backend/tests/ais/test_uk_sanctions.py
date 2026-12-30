"""The UK list: reading its file, never losing our copy, and matching ships beside the US list."""

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.api import vessels as vessels_api
from app.api.analytics import get_sanctioned_vessels
from app.models import SanctionsListCopy, Vessel
from app.schemas import SanctionMatch
from app.services import sanctions, uk_sanctions_fetcher as fetcher
from app.types.hull import Hull, ShipId

SAMPLE = Path(__file__).parents[1] / "fixtures" / "uk_sanctions_list.csv"
NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
RUSSIA = "The Russia (Sanctions) (EU Exit) Regulations 2019"
UK_IMO, US_IMO, BOTH_IMO = 9413559, 9408695, 9223887


def test_each_ship_is_read_once_with_its_main_name():
    found = fetcher.read_uk_list(SAMPLE)
    assert found.list_date == date(2026, 12, 23)
    assert {ship.uid: (ship.name, ship.imo, ", ".join(ship.measures), ship.designated_on) for ship in found.ships} == {
        "RUS2351": ("ANTARKTIKA", 9413559, "Shipping sanctions", date(2025, 5, 9)),
        "DPR0075": ("Petrel 8", 9562233, "Asset freeze, Prohibition of port entry", date(2017, 10, 3)),
        "DPR0120": ("Min Ning De You 078", None, "Prohibition of port entry", date(2018, 3, 30)),
        "LIB0066": ("Lynn S 6", 9132923, "Shipping & Trade Sanctions", date(2020, 9, 1)),
    }


@pytest.mark.parametrize(
    "regime, program",
    [
        (RUSSIA, "Russia sanctions"),
        ("The Democratic People's Republic of Korea (Sanctions) (EU Exit) Regulations 2019", "North Korea sanctions"),
        ("Something new", "Something new"),
    ],
)
def test_the_regime_is_shown_in_plain_words(regime, program):
    assert sanctions.plain_program("UK", regime) == program


def _file(tmp_path, text):
    path = tmp_path / "list.csv"
    path.write_text(text)
    return path


@pytest.mark.parametrize(
    "change, reason",
    [
        (lambda text: "", "report date"),
        (lambda text: "<html>Not available</html>", "report date"),
        (lambda text: text.replace("IMO number,", "Ship number,", 1), "IMO number"),
        (lambda text: text.replace("Designation Type", "Type", 1), "Designation Type"),
        (lambda text: text + '"' + "x" * (csv.field_size_limit() + 1), "not a readable CSV"),
    ],
)
def test_a_file_in_another_form_is_refused(tmp_path, change, reason):
    with pytest.raises(fetcher.BadSanctionsFile, match=reason):
        fetcher.read_uk_list(_file(tmp_path, change(SAMPLE.read_text())))


def _use_server(monkeypatch, copy, answer):
    """A stored copy, and a server that gives ``answer``."""
    asked = []

    def handler(request):
        asked.append(request)
        return answer(request)

    session = MagicMock(get=AsyncMock(return_value=copy), execute=AsyncMock(), merge=AsyncMock(), commit=AsyncMock())
    opened = MagicMock(__aenter__=AsyncMock(return_value=session), __aexit__=AsyncMock(return_value=False))
    monkeypatch.setattr(fetcher, "async_session", lambda: opened)
    monkeypatch.setattr(fetcher, "mark_earlier_meetings", AsyncMock(return_value=0))
    client = httpx.AsyncClient
    monkeypatch.setattr(fetcher.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(handler)))
    return session, asked


def _copy(ships=4):
    return SanctionsListCopy(
        listed_by="UK", list_date=date(2026, 12, 1), checked_at=NOW - timedelta(days=1), etag='"old"', ships=ships
    )


async def test_an_unchanged_list_is_not_downloaded_again(monkeypatch):
    copy = _copy()
    session, asked = _use_server(monkeypatch, copy, lambda request: httpx.Response(304))
    assert await fetcher.UkSanctionsFetcher().fetch_and_store() is False
    assert [request.headers["If-None-Match"] for request in asked] == ['"old"']
    assert copy.checked_at > NOW - timedelta(days=1) and copy.list_date == date(2026, 12, 1)
    session.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "ships_before, minimum, body",
    [
        (4, 1, b""),
        (4, 1, b"<html>Service unavailable</html>"),
        (693, 1, SAMPLE.read_bytes()),  # 3 ships, where we had 693
        (3, 300, SAMPLE.read_bytes()),  # Too few for any list
    ],
)
async def test_a_bad_file_never_replaces_our_copy(monkeypatch, ships_before, minimum, body):
    monkeypatch.setattr(fetcher, "_MIN_SHIPS", minimum)
    copy = _copy(ships_before)
    session, _ = _use_server(monkeypatch, copy, lambda request: httpx.Response(200, content=body))
    with pytest.raises(fetcher.BadSanctionsFile):
        await fetcher.UkSanctionsFetcher().fetch_and_store()
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()
    assert (copy.etag, copy.checked_at) == ('"old"', NOW - timedelta(days=1))  # So it shows as old


async def test_a_good_file_replaces_our_copy(monkeypatch):
    monkeypatch.setattr(fetcher, "_MIN_SHIPS", 1)
    answer = httpx.Response(200, content=SAMPLE.read_bytes(), headers={"ETag": '"new"'})
    session, _ = _use_server(monkeypatch, _copy(3), lambda request: answer)
    assert await fetcher.UkSanctionsFetcher().fetch_and_store() is True
    _, stored = session.execute.await_args_list[1].args
    assert len(stored) == 4
    [saved] = session.merge.await_args.args
    assert (saved.etag, saved.list_date, saved.ships) == ('"new"', date(2026, 12, 23), 3)


LISTINGS = [
    ("UK", UK_IMO, None, "ANTARKTIKA", RUSSIA, None, "Shipping sanctions", date(2025, 5, 9)),
    ("US", US_IMO, None, "BAY GLOBAL", "IRAN", None, None, None),
    ("UK", BOTH_IMO, None, "SURYA", RUSSIA, None, "Shipping sanctions", date(2025, 2, 24)),
    ("US", BOTH_IMO, None, "SURYA OLD", "RUSSIA-EO14024", None, None, None),
]


def _db(*answers):
    return MagicMock(execute=AsyncMock(side_effect=[MagicMock(**answer) for answer in answers]))


SHIPS = [
    Vessel(mmsi=1, imo=UK_IMO, name="RENAMED"), Vessel(mmsi=2, imo=US_IMO, name="BAY GLOBAL"),
    Vessel(mmsi=3, imo=BOTH_IMO, name="SURYA"), Vessel(mmsi=4, imo=None, name="MAYBE"),
]


@pytest.fixture
def possibly_on_the_uk_list(monkeypatch):
    """Ship 4 probably is the ship that used MMSI 9, which is on the UK list."""
    listing = sanctions._Listing("UK", "ANTARKTIKA", "Russia sanctions", UK_IMO)
    match = sanctions._match(listing, "imo", UK_IMO, 9, certain=False)
    monkeypatch.setattr(sanctions, "_checked", {4: sanctions._Checked(None, {"UK": match})})


async def test_the_endpoint_says_which_lists_a_ship_is_on(possibly_on_the_uk_list):
    ages = [
        SimpleNamespace(listed_by="US", ships=1500, list_date=None, checked_at=NOW),
        SimpleNamespace(listed_by="UK", ships=694, list_date=date(2026, 12, 23), checked_at=NOW),
    ]
    db = _db(
        {"all.return_value": ages}, {"scalars.return_value.all.return_value": SHIPS[:3]}, {"all.return_value": LISTINGS}
    )
    answer = await get_sanctioned_vessels(limit=2, db=db)
    assert (answer["total_ofac_vessels"], answer["total_uk_vessels"]) == (1500, 694)
    assert answer["matched_tracked_count"] == 3  # All of them, also when fewer are asked for
    assert [(ship["mmsi"], ship["listed_by"], ship["program"]) for ship in answer["vessels"]] == [
        (1, ["UK"], "Russia sanctions"), (2, ["US"], "IRAN"),
    ]
    assert [(ship["mmsi"], ship["listed_by"], ship["certain"]) for ship in answer["matched_otherwise"]] == [(4, "UK", False)]


async def test_a_ship_on_the_map_names_every_list(monkeypatch, possibly_on_the_uk_list):
    for name in ("_get_schedule_summary_map", "_get_port_name_map", "_get_cargo_inference_map"):
        monkeypatch.setattr(vessels_api, name, AsyncMock(return_value={}))
    uk_only, us_only, both, possible = await vessels_api.serialize_vessels(_db({"all.return_value": LISTINGS}), SHIPS)

    assert (uk_only.is_sanctioned, uk_only.sanctions_program) == (True, "Russia sanctions")
    assert (uk_only.sanction.listed_by, uk_only.sanction.confirmed_by, uk_only.sanction.also_listed) == ("UK", "imo", [])
    assert (uk_only.sanction.measures, uk_only.sanction.listed_since) == ("Shipping sanctions", date(2025, 5, 9))
    assert (us_only.is_sanctioned, us_only.sanction.listed_by, us_only.sanction.also_listed) == (True, "US", [])
    assert (both.sanctions_program, both.sanction.listed_by) == ("RUSSIA-EO14024", "US")
    [other] = both.sanction.also_listed
    assert (other.listed_by, other.program, other.listed_name) == ("UK", "Russia sanctions", "SURYA")
    assert (possible.is_sanctioned, possible.sanctions_program, possible.sanction.certain) == (False, None, False)


async def test_a_sure_match_comes_before_a_possible_one_on_the_us_list(monkeypatch):
    """Its MMSI is on the US list for another name, and its IMO number is on the UK list."""
    monkeypatch.setattr(sanctions, "_checked", {})
    rows = [LISTINGS[0], ("US", None, 1, "SOMEONE ELSE", "IRAN", None, None, None)]
    ship = sanctions.ShipDetails(1, UK_IMO, "RENAMED", None)
    match = (await sanctions.find_sanctions(_db({"all.return_value": rows}), [ship]))[1]
    assert (match.listed_by, match.certain) == ("UK", True)
    assert [(other.listed_by, other.certain) for other in match.also_listed] == [("US", False)]
    hull = Hull((ShipId(1, UK_IMO),), current=None)
    assert await sanctions.find_hull_sanction(_db({"all.return_value": rows}), ship, hull) == match


def test_a_ship_plainly_on_one_list_is_not_among_the_carried_ones(monkeypatch):
    def match(listed_by, number, **changes):
        return SanctionMatch(
            listed_by=listed_by, certain=True, program="X", listed_name="X", matched_on="imo", matched_number=number, **changes
        )

    monkeypatch.setattr(sanctions, "_checked", {
        1: sanctions._Checked(UK_IMO, {"UK": match("UK", UK_IMO), "US": match("US", US_IMO, same_ship_mmsi=9)}),
        2: sanctions._Checked(UK_IMO, {"US": match("US", US_IMO, same_ship_mmsi=9)}),
        3: sanctions._Checked(UK_IMO, {"UK": match("UK", UK_IMO), "US": None}),
    })
    assert list(sanctions.carried_sanctions()) == [2]
    assert sanctions.refused_mmsis() == [3]
