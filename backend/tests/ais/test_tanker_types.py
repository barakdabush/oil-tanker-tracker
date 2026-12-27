"""Tanker type and size class: from the register, the name, the hull, the feed, or the size."""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.services.ais_ingestion import _set_feed_tanker_type
from app.services.hormuz_now_ingestion import parse_hormuz_snapshot
from app.services.vessel_registry_fetcher import add_us_fleet, changes_for_vessel, parse_registry_csv, ships_of_another_kind
from app.services.vessel_writer import _vessel_upsert
from app.utils.geo import bow_direction
from app.utils.tanker_types import SOURCES_ABOVE_FEED, size_class, type_from_text
from app.utils.vessel_registry import RegistryEntry


def _ship(**overrides):
    ship = dict(
        mmsi=1, imo=9000001, name="ATLAS", length=183.0, beam=32.0, dwt=None, dwt_source=None, is_gas_carrier=None,
        max_draft=None, registered_draft=None, tanker_type=None, tanker_type_source=None, is_other_ship=None,
    )
    return SimpleNamespace(**(ship | overrides))


def _classify(entry=None, **overrides):
    changes = changes_for_vessel(_ship(**overrides), entry)
    return changes["tanker_type"], changes["tanker_type_source"]


@pytest.mark.parametrize(
    "wording, expected",
    [
        ("Crude Oil Tanker", "crude"), ("Shuttle Tanker", "crude"), ("Oil Products Tanker", "product"),
        ("Oil Product / Chemical Tanker", "product"), ("Oil/Chemical Tanker", "product"),
        ("Chemical/Oil Products Tanker", "product"), ("Chemical tanker", "chemical"), ("LNG Carrier", "lng"),
        ("Lng Tanker", "lng"), ("Gas Carrier (other than LNG)", "lpg"), ("Gas carrier", "lpg"), ("Lpg Tanker", "lpg"),
        ("Bunkering Tanker", "special"), ("Asphalt/Bitumen Tanker", "special"), ("Oil tanker", None), ("Tanker", None),
        ("Tanker A", None), ("Edible Oil Tanker", None), ("CO2 Tanker", None), ("Articulated Pusher Tug", None),
        ("", None), (None, None),
    ],
)
def test_register_wording(wording, expected):
    assert type_from_text(wording) == expected


def test_register_beats_name_feed_and_size():
    entry = RegistryEntry(1, "Oil Products Tanker", 49_000, 30_000)
    assert _classify(entry, name="GAS STAR", tanker_type="crude", tanker_type_source="hormuz_now") == ("product", "registry")


def test_register_row_without_tonnage_still_tells_the_type():
    assert _classify(RegistryEntry(1, "LNG carrier", None, None)) == ("lng", "registry")


def test_register_row_of_another_ship_is_rejected():
    assert _classify(RegistryEntry(1, "Crude Oil Tanker", 299_000, 160_000)) == (None, None)


def test_no_product_tanker_is_as_large_as_a_suezmax():
    entry = RegistryEntry(1, "Oil Product / Chemical Tanker", 157_000, 81_000)
    assert _classify(entry, length=277.0, beam=48.0) == ("crude", "size")


@pytest.mark.parametrize(
    "name, length, beam, expected",
    [
        ("KITA LNG", 120.0, 20.0, ("lng", "name")), ("GASLOG GREECE", None, None, ("lng", "name")),
        ("GAS VENUS", 180.0, 29.0, ("lpg", "name")), ("AL GAS", 295.0, 46.0, ("lng", "name")),
        ("AL WAKRAH", 298.0, 46.0, ("lng", "hull")), ("BATANGAS STAR", 100.0, 16.0, (None, None)),
    ],
)
def test_name_and_hull(name, length, beam, expected):
    assert _classify(name=name, length=length, beam=beam) == expected


def test_oil_tanker_in_the_register_is_not_a_gas_carrier_by_its_hull():
    assert _classify(RegistryEntry(1, "Oil tanker", 120_500, 70_000), length=295.0, beam=46.0) == ("crude", "size")


def test_feed_type_is_kept_but_not_against_a_gas_name():
    feed = dict(tanker_type="chemical", tanker_type_source="hormuz_now")
    assert changes_for_vessel(_ship(**feed), None)["tanker_type_source"] == "hormuz_now"
    assert _classify(name="GAS VENUS", **feed) == ("lpg", "name")


@pytest.mark.parametrize("length, beam, expected", [(333.0, 60.0, "crude"), (250.0, 44.0, "crude"), (228.0, 32.0, None), (100.0, 16.0, None)])
def test_size_alone_only_suggests_crude_from_aframax_up(length, beam, expected):
    assert _classify(length=length, beam=beam) == (expected, "size" if expected else None)


@pytest.mark.parametrize(
    "dwt, expected",
    [(200_000, "VLCC"), (199_999, "Suezmax"), (120_000, "Suezmax"), (80_000, "Aframax"), (55_000, "Panamax"),
     (25_000, "MR"), (10_000, "Handy"), (9_999, "Small")],
)
def test_size_by_sourced_deadweight(dwt, expected):
    assert size_class(dwt, "registry", 333.0, 60.0) == expected


def test_size_falls_back_to_length_when_the_deadweight_is_a_guess():
    assert size_class(9_000, None, 333.0, 60.0) == "VLCC"
    assert size_class(None, None, 40.0, None) == "Small"
    assert size_class(300_000, None, None, None) is None
    assert all(size_class(None, None, float(length), None) for length in range(60, 420, 5))


def test_ships_the_register_calls_something_else_are_listed():
    ships = [_ship(mmsi=1, imo=1, name="TUG ONE"), _ship(mmsi=2, imo=2), _ship(mmsi=3, imo=3), _ship(mmsi=4, imo=None)]
    entries = {1: RegistryEntry(1, "Articulated Pusher Tug", None, None), 2: RegistryEntry(2, "Oil tanker", 1, 1),
               3: RegistryEntry(3, "", 1, 1)}
    assert ships_of_another_kind(ships, entries) == ["TUG ONE (MMSI 1, IMO 1): Articulated Pusher Tug"]


REGISTER = """imo,deadweight,gross_tonnage,ship_type,sources,mmsi
9320556,,90049,Passenger ship (Cruise Passenger ship),eu_mrv,310624000
9578969,45200,50720,Container/ro-ro cargo ship,eu_mrv,247314200
9417713,4250,7473,Other ship types,eu_mrv,257709000
8222666,,1032,Passengers Ship,,477995063
9240445,,70933,Combination carrier,eu_mrv,
9710191,,29923,Cargo,,338188000
9369423,798,1052,Pusher Tug,,366341000
9603843,,,Bulk Carrier,,574000920
9691474,,,Cargo,,525023160
9000001,,,Passengers Ship,,311000001
9000002,49000,30000,Oil tanker,eu_mrv,311000002
"""


@pytest.mark.parametrize("imo, mmsi, hidden", [
    (9320556, 310624000, True),   # QUEEN VICTORIA, a cruise ship
    (9578969, 303829046, True),   # CAPE STARR: a new flag and MMSI, but the type is verified
    (9417713, 257709000, True),   # SIEM TOPAZ, an offshore ship
    (8222666, 477995063, True),   # MAN FOO, a ferry in Hong Kong
    (9240445, 352898793, None),   # NORAH: a combination carrier can carry oil
    (9710191, 338188000, None),   # INDEPENDENCE: a real tanker that the register calls "Cargo"
    (9369423, 366341000, None),   # PRIDE: a tug that pushes an oil barge
    (9603843, 574000920, None),   # A type that was not verified and could be a mistake
    (9691474, 525023160, None),   # SPOB SEROJA VIII, an oil barge
    (9000001, 311000009, None),   # Not verified, and another MMSI: perhaps a wrong IMO
    (9000002, 311000002, None),
    (9000003, 311000003, None),   # Not in the register
])
def test_only_what_is_surely_no_tanker_is_hidden(imo, mmsi, hidden):
    entries = parse_registry_csv(REGISTER.splitlines(keepends=True), {imo})
    changes = changes_for_vessel(_ship(imo=imo, mmsi=mmsi, is_other_ship=not hidden), entries.get(imo))
    assert changes["is_other_ship"] is hidden


def test_the_us_fleet_list_keeps_what_the_register_knows():
    entries = parse_registry_csv(REGISTER.splitlines(keepends=True), {9320556})
    add_us_fleet(entries, ["IMO NUMBER,Ship Type,Gross Tons,Deadweight Tons\n", "9320556,Tanker,1,7000\n"], {9320556})
    entry = entries[9320556]
    assert (entry.deadweight, entry.is_type_verified, entry.mmsi) == (7000, True, 310624000)


def test_parser_keeps_a_row_that_only_has_a_type():
    lines = ["imo,deadweight,gross_tonnage,ship_type\n", "9000001,,,LNG carrier\n", "9000002,,,\n"]
    assert set(parse_registry_csv(lines, {9000001, 9000002})) == {9000001}


def test_feed_wording_is_used_directly():
    fields = ["id", "name", "lat", "lon", "category", "type", "length", "ageMin"]
    rows = [["1", "A", 26.0, 56.0, "tanker", "LPG Tanker", 200, 1], ["2", "B", 26.0, 56.0, "tanker", "Tanker", 200, 1]]
    gas, plain = parse_hormuz_snapshot({"fields": fields, "rows": rows})
    batch: dict = {}
    _set_feed_tanker_type(batch, plain)
    assert batch == {}
    _set_feed_tanker_type(batch, gas)
    assert batch == {"tanker_type": "lpg", "tanker_type_source": "hormuz_now"}


def test_feed_never_replaces_a_better_source():
    row = {"mmsi": 1, "tanker_type": "chemical", "tanker_type_source": "hormuz_now"}
    sql = str(_vessel_upsert([row], set(row)).compile(dialect=postgresql.dialect()))
    for column in ("tanker_type", "tanker_type_source"):
        assert f"THEN vessels.{column} ELSE coalesce(excluded.{column}, vessels.{column}) END" in sql
    assert set(SOURCES_ABOVE_FEED) == {"registry", "name", "hull"}


@pytest.mark.parametrize(
    "heading, course, speed, expected",
    [(90, 200, 12, 90), (511, 200, 12, 200), (None, 200.4, 2.0, 200), (None, 200, 0.4, None), (511, 360, 12, None),
     (0, 200, 0, 0), (None, None, None, None)],
)
def test_bow_direction(heading, course, speed, expected):
    assert bow_direction(heading, course, speed) == expected
