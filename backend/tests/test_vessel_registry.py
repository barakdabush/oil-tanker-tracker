"""Deadweights from the ship register, and the cargo weight built on them."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.dialects import postgresql

from app.services import vessel_registry_fetcher
from app.services.vessel_registry_fetcher import add_us_fleet, changes_for_vessel, parse_registry_csv
from app.services.vessel_writer import _vessel_upsert
from app.utils.cargo import estimate_cargo_weight, estimate_dwt_from_dimensions, sourced_dwt
from app.utils.vessel_registry import RegistryEntry, match_registry

CSV = """imo,deadweight,gross_tonnage,ship_type,builder
9000001,300000,160000,Crude Oil Tanker,"Yard
on two lines"
9000002,,30000,Oil tanker,
9000003,50000,30000,Tanker,
9000004,,,Tanker,
"""

NO_TYPE = {"tanker_type": None, "tanker_type_source": None, "is_other_ship": None}


def _ship(**overrides):
    ship = dict(name="ATLAS", length=333.0, beam=60.0, dwt=None, dwt_source=None, is_gas_carrier=None,
                registered_draft=None, max_draft=None, tanker_type=None, tanker_type_source=None, last_seen=None,
                mmsi=311000001, is_other_ship=None)
    return SimpleNamespace(**(ship | overrides))


def _match(entry, **overrides):
    ship = vars(_ship(**overrides))
    for column in ("is_gas_carrier", "registered_draft", "dwt", "max_draft", "tanker_type", "tanker_type_source", "last_seen",
                   "mmsi", "is_other_ship"):
        ship.pop(column)
    return match_registry(entry, **ship)


def test_parser_keeps_only_our_ships_with_a_tonnage_or_type():
    entries = parse_registry_csv(CSV.splitlines(keepends=True), {9000001, 9000002, 9000004})
    assert set(entries) == {9000001, 9000002, 9000004}
    assert entries[9000001].deadweight == 300000
    assert entries[9000002].deadweight is None


def test_registered_deadweight_replaces_any_value():
    match = _match(RegistryEntry(1, "Crude Oil Tanker", 299_000, 160_000), dwt_source="hormuz_now")
    assert (match.dwt, match.dwt_source, match.is_gas_carrier) == (299_000, "registry", False)


def test_gross_tonnage_replaces_our_guess_but_not_a_feed_value():
    entry = RegistryEntry(1, "Oil tanker", None, 30_000)
    ship = _ship(length=183.0, beam=32.0, dwt=47_300.0)
    assert changes_for_vessel(ship, entry) == {"dwt": 48_900, "dwt_source": "gross_tonnage", "is_gas_carrier": False, "registered_draft": None} | NO_TYPE
    ship.dwt = 49_517.0  # not a whole hundred, so hormuz.now reported it
    assert changes_for_vessel(ship, entry) == {"dwt_source": "hormuz_now", "is_gas_carrier": False, "registered_draft": None} | NO_TYPE


def test_ship_without_any_source_keeps_a_refreshed_guess_that_is_never_shown():
    ship = _ship(length=100.0, beam=16.0, dwt=7_200.0)
    changes = changes_for_vessel(ship, None)
    assert changes == {"dwt": estimate_dwt_from_dimensions(100.0, 16.0), "dwt_source": None, "registered_draft": None} | NO_TYPE
    assert changes["dwt"] == pytest.approx(5_200)
    assert sourced_dwt(changes["dwt"], changes["dwt_source"]) is None
    assert changes_for_vessel(_ship(length=100.0, beam=16.0, **changes), None) is None


def test_us_fleet_list_only_fills_gaps():
    entries = parse_registry_csv(CSV.splitlines(keepends=True), {9000001, 9000002})
    us_list = ["IMO NUMBER,Ship Type,Gross Tons,Deadweight Tons\n",
               '9000001,Tanker,"160,000","111,111"\n', '9000002,Tanker,"30,000","49,000"\n', "9000009,Tanker,1,1\n"]
    add_us_fleet(entries, us_list, {9000001, 9000002})
    assert entries[9000001].deadweight == 300_000
    assert (entries[9000002].deadweight, entries[9000002].deadweight_source) == (49_000, "us_fleet_list")
    assert set(entries) == {9000001, 9000002}


def test_pusher_tug_with_its_barge_is_left_alone():
    assert _match(RegistryEntry(1, "Pusher Tug", 798, 1052), length=209.0, beam=23.0) is None


def test_lng_carrier_gets_its_small_deadweight():
    match = _match(RegistryEntry(1, "LNG Carrier", None, 100_000), name="AL WAKRAH", length=298.0, beam=46.0)
    assert match.dwt == 80_000 and match.is_gas_carrier


def test_ship_already_up_to_date_is_not_written_again():
    entry = RegistryEntry(1, "Crude Oil Tanker", 299_000, 160_000)
    changes = changes_for_vessel(_ship(), entry)
    assert changes == {"dwt": 299_000, "dwt_source": "registry", "is_gas_carrier": False, "registered_draft": None,
                       "tanker_type": "crude", "tanker_type_source": "registry", "is_other_ship": None}
    assert changes_for_vessel(_ship(**changes), entry) is None


def _weight(draft=22.5, status="laden", **overrides):
    hull = dict(own_empty_draft=None, own_full_draft=None, length_m=333.0, beam_m=60.0, dwt=300_000.0, dwt_source="registry")
    return estimate_cargo_weight(draft, cargo_status=status, **(hull | overrides))


def test_full_vlcc_carries_about_270_thousand_tonnes():
    weight = _weight()
    assert weight.tonnes == pytest.approx(270_800, abs=500)
    assert weight.low < weight.tonnes <= weight.high <= 300_000


def test_guessed_deadweight_gives_no_cargo_weight():
    assert _weight(dwt_source=None) is None
    assert _weight(10.0, status="ballast", dwt_source=None).tonnes == 0


def test_registered_deadweight_narrows_the_range():
    known, guessed = _weight(16.0), _weight(16.0, dwt_source="gross_tonnage")
    assert known.tonnes == guessed.tonnes
    assert known.high - known.low < guessed.high - guessed.low


def test_empty_gas_and_unknown_ships():
    assert _weight(10.0, status="ballast").tonnes == 0
    assert _weight(is_gas_carrier=True) is None
    assert _weight(None, status="unknown") is None


@pytest.mark.asyncio
async def test_register_is_still_used_when_the_us_list_fails(monkeypatch):
    ship = _ship(mmsi=1, imo=9000001)
    session = MagicMock(execute=AsyncMock(return_value=MagicMock(all=lambda: [ship])))

    @asynccontextmanager
    async def fake_session():
        yield session

    async def download(url, read_lines):
        if url == vessel_registry_fetcher.US_FLEET_CSV_URL:
            raise httpx.ConnectError("down")
        return read_lines(CSV.splitlines(keepends=True))

    fetcher = vessel_registry_fetcher.VesselRegistryFetcher()
    store = AsyncMock()
    monkeypatch.setattr(vessel_registry_fetcher, "async_session", fake_session)
    monkeypatch.setattr(fetcher, "_download", download)
    monkeypatch.setattr(fetcher, "_store", store)

    assert await fetcher.fetch_and_store() == 1
    [(mmsi, changes)] = store.await_args.args[0]
    assert (mmsi, changes["dwt"], changes["dwt_source"]) == (1, 300_000, "registry")


def test_feeds_never_replace_a_sourced_deadweight():
    row = {"mmsi": 1, "dwt": 47_300.0, "dwt_source": "hormuz_now", "length": 183.0}
    sql = str(_vessel_upsert([row], set(row)).compile(dialect=postgresql.dialect()))
    for number, column in enumerate(("dwt", "dwt_source"), start=1):
        assert (
            f"{column} = CASE WHEN (vessels.dwt_source IS NOT NULL AND (vessels.dwt_source != %(dwt_source_{number})s "
            f"OR excluded.dwt_source IS NULL)) THEN vessels.{column} "
            f"ELSE coalesce(excluded.{column}, vessels.{column}) END"
        ) in sql
    assert "length = coalesce(excluded.length, vessels.length)" in sql


def test_registered_draught_is_kept_only_when_it_fits():
    entry = RegistryEntry(1, "Crude Oil Tanker", 299_000, 160_000, draught=22.5)
    assert changes_for_vessel(_ship(), entry)["registered_draft"] == 22.5
    read_while_empty = RegistryEntry(1, "Crude Oil Tanker", 299_000, 160_000, draught=10.9)
    assert changes_for_vessel(_ship(registered_draft=10.9), read_while_empty)["registered_draft"] is None
