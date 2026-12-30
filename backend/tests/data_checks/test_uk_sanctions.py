"""The UK list beside the US list, on a real PostgreSQL: from the file to the map, the events and the system page."""

from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.analytics import get_sanctioned_vessels
from app.api.system import _build_system_health
from app.api.vessels import serialize_vessels
from app.models import Vessel
from app.services import sanctions, uk_sanctions_fetcher as module
from tests.data_checks.cases import listing, ship, sts, uk_listing

SAMPLE = (Path(__file__).parents[1] / "fixtures" / "uk_sanctions_list.csv").read_bytes()
UK_IMO, OTHER_UK_IMO, US_IMO = 9413559, 9562233, 9408695
UK_SHIP, US_SHIP, BOTH, CARRIED, CLEAN = range(311000001, 311000006)


@pytest.fixture
def government(session, monkeypatch):
    """What the server of the UK government answers."""
    answers = {"body": SAMPLE, "etag": '"1"'}

    def handler(request):
        if request.headers.get("If-None-Match") == answers["etag"]:
            return httpx.Response(304)
        return httpx.Response(200, content=answers["body"], headers={"ETag": answers["etag"]})

    sessions, client = async_sessionmaker(session.bind, expire_on_commit=False), httpx.AsyncClient
    monkeypatch.setattr(module, "async_session", sessions)
    monkeypatch.setattr(sanctions, "async_session", sessions)
    monkeypatch.setattr(sanctions, "_checked", {})
    monkeypatch.setattr(module, "_MIN_SHIPS", 3)
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(handler)))
    return answers


def _identity(mmsi: int, imo: int, days_ago: int, until_days_ago: int) -> str:
    return (
        "INSERT INTO vessel_identities (mmsi, imo, name, source, first_seen, last_seen) VALUES "
        f"({mmsi}, {imo}, 'OLD', 'ais', now() - interval '{days_ago} days', now() - interval '{until_days_ago} days')"
    )


async def test_the_lists_stay_apart_and_a_bad_file_changes_nothing(db, session, government):
    db.execute(listing(1, imo=US_IMO))
    fetcher = module.UkSanctionsFetcher()
    assert await fetcher.fetch_and_store() is True
    assert await fetcher.fetch_and_store() is False  # As after every deploy

    government |= {"etag": '"2"', "body": b"Report Date: 24-Dec-2026\n<html>"}
    with pytest.raises(module.BadSanctionsFile):
        await fetcher.fetch_and_store()
    db.execute("SELECT uid FROM uk_sanctioned_vessels ORDER BY uid")
    assert [uid for uid, in db.fetchall()] == ["DPR0075", "DPR0120", "LIB0066", "RUS2351"]
    db.execute("SELECT count(*) FROM ofac_sanctioned_vessels")
    assert db.fetchone() == (1,)

    lines = SAMPLE.split(b"\n")
    government |= {"etag": '"3"', "body": b"\n".join(line for line in lines if b"DPR0120" not in line)}
    assert await fetcher.fetch_and_store() is True
    db.execute("SELECT count(*) FROM uk_sanctioned_vessels")
    assert db.fetchone() == (3,)  # A ship taken off the list goes


async def test_every_screen_names_the_same_lists(db, session, government):
    for statement in (
        listing(1, imo=US_IMO), listing(2, imo=OTHER_UK_IMO),
        ship(UK_SHIP, imo=UK_IMO), ship(US_SHIP, imo=US_IMO), ship(BOTH, imo=OTHER_UK_IMO),
        ship(CARRIED), _identity(CARRIED, UK_IMO, 40, 30), ship(CLEAN, imo=9074729),
    ):
        db.execute(statement)
    await module.UkSanctionsFetcher().fetch_and_store()
    await sanctions.refresh_checked_ships()

    ships = [await session.get(Vessel, mmsi) for mmsi in (UK_SHIP, US_SHIP, BOTH, CARRIED, CLEAN)]
    shown = {ship.mmsi: ship.sanction for ship in await serialize_vessels(session, ships)}
    lists = {
        mmsi: match and [(m.listed_by, m.certain) for m in (match, *match.also_listed)] for mmsi, match in shown.items()
    }
    assert (lists[UK_SHIP], lists[US_SHIP]) == ([("UK", True)], [("US", True)])
    assert lists[BOTH] == [("US", True), ("UK", True)]
    assert lists[CLEAN] is None
    assert [name for name, _ in lists[CARRIED]] == ["UK"]  # By an IMO number that it sent before

    answer = await get_sanctioned_vessels(limit=50, db=session)
    assert {found["mmsi"]: found["listed_by"] for found in answer["vessels"]} == {
        UK_SHIP: ["UK"], US_SHIP: ["US"], BOTH: ["US", "UK"],
    }
    assert [found["mmsi"] for found in answer["matched_otherwise"]] == [CARRIED]
    assert (answer["total_ofac_vessels"], answer["total_uk_vessels"]) == (2, 4)
    assert [(age.listed_by, str(age.list_date)) for age in answer["lists"]] == [("US", "None"), ("UK", "2026-12-23")]


async def test_a_list_that_we_never_loaded_is_not_named(db, session, government):
    db.execute(listing(1, imo=US_IMO))
    answer = await get_sanctioned_vessels(limit=50, db=session)
    assert ([age.listed_by for age in answer["lists"]], answer["total_uk_vessels"]) == (["US"], None)


async def test_earlier_events_are_marked_from_the_day_a_ship_was_listed(db, session, government):
    days = {"after": 10, "before": 800}  # It was listed on 9 May 2025
    for statement in (
        ship(UK_SHIP, imo=UK_IMO), ship(CLEAN, imo=9074729), ship(US_SHIP),
        sts(UK_SHIP, CLEAN, hours_ago=24 * days["after"], sanctioned_vessel="false", confidence=0.7),
        sts(CLEAN, UK_SHIP, hours_ago=24 * days["after"] - 48, sanctioned_vessel="NULL", confidence=0.9),
        sts(UK_SHIP, CLEAN, hours_ago=24 * days["before"], sanctioned_vessel="false", confidence=0.7),
        sts(US_SHIP, CLEAN, hours_ago=24 * days["after"], sanctioned_vessel="false", confidence=0.7),
        sts(UK_SHIP, CLEAN, hours_ago=24, sanctioned_vessel="false", confidence=0.7, status="'dismissed'"),
    ):
        db.execute(statement)
    fetcher = module.UkSanctionsFetcher()
    await fetcher.fetch_and_store()
    await fetcher.fetch_and_store()  # Raises the confidence only once

    db.execute("SELECT sanctioned_vessel, confidence, status FROM sts_events ORDER BY start_time")
    assert [(marked, round(confidence, 2), status) for marked, confidence, status in db.fetchall()] == [
        (False, 0.7, "detected"), (True, 0.9, "detected"), (False, 0.7, "detected"), (True, 1.0, "detected"),
        (False, 0.7, "dismissed"),
    ]
    db.execute("SELECT count(*) FROM data_repair_undo WHERE table_name = 'sts_events'")
    assert db.fetchone() == (2,)


@pytest.mark.parametrize("hours, status", [(13, "healthy"), (30, "stale")])
async def test_the_system_page_shows_the_date_of_the_list(db, session, hours, status):
    db.execute(uk_listing("RUS2351", UK_IMO))
    db.execute(
        "INSERT INTO sanctions_list_copies (listed_by, list_date, checked_at, ships) "
        "VALUES ('UK', '2026-12-23', now() - interval '1 hour' * %s, 1)", (hours,)
    )
    pipelines = (await _build_system_health(db=session))["pipelines"]
    [uk] = [pipeline for pipeline in pipelines if pipeline["name"] == "UK Sanctions List"]
    assert (uk["latest_at"], uk["count"], uk["status"]) == ("2026-12-23", 1, status)
