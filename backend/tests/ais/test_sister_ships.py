"""A ship no source knows borrows the deadweight of register ships of the same size."""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.services import vessel_registry_fetcher as fetcher
from app.services.vessel_writer import _vessel_upsert
from app.utils.cargo import estimate_cargo_weight, estimate_dwt_from_dimensions, own_dwt, sourced_dwt
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE, is_inland_tank_barge
from app.utils.sister_ships import SisterShips
from app.utils.vessel_registry import RegistryEntry

REGISTER = """imo,deadweight,gross_tonnage,ship_type,length,beam
9000001,49000,,Oil Products Tanker,183,32
9000002,50000,,Crude Oil Tanker,183,32
9000003,51000,,Chemical/Oil Tanker,184,32
9000004,26000,,LPG Tanker,183,32
9000005,70000,,Bulk Carrier,183,32
"""


def _sisters(register: str = REGISTER) -> SisterShips:
    sisters = SisterShips()
    fetcher.parse_registry_csv(register.splitlines(keepends=True), set(), sisters)
    return sisters


def _ship(**fields):
    ship = dict(mmsi=311000001, imo=None, name="ATLAS", length=183.0, beam=32.0, dwt=None, dwt_source=None,
                is_gas_carrier=None, max_draft=None, registered_draft=None, tanker_type=None, tanker_type_source=None,
                last_seen=None, is_other_ship=None)
    return SimpleNamespace(**(ship | fields))


def test_median_of_oil_tankers_of_the_same_size_also_when_length_and_beam_are_swapped():
    assert _sisters().deadweight(183.0, 32.0) == _sisters().deadweight(32.0, 183.0) == 50_000


@pytest.mark.parametrize("length, beam", [(250.0, 44.0), (183.0, None), (None, 32.0), (50.0, 9.0)])
def test_nothing_is_borrowed_without_matching_sisters(length, beam):
    assert _sisters().deadweight(length, beam) is None


def test_two_sisters_are_too_few():
    assert _sisters("\n".join(REGISTER.splitlines()[:3])).deadweight(183.0, 32.0) is None


def test_daily_register_job_gives_an_unknown_ship_a_marked_estimate_and_cargo_weight():
    changes = fetcher.changes_for_vessel(_ship(), None, _sisters())

    assert (changes["dwt"], changes["dwt_source"]) == (50_000, "sister_ships")
    weight = estimate_cargo_weight(
        None, cargo_status="laden", own_empty_draft=None, own_full_draft=None, length_m=183.0, beam_m=32.0,
        dwt=changes["dwt"], dwt_source=changes["dwt_source"],
    )
    assert weight.low < weight.tonnes < weight.high


@pytest.mark.parametrize("fields", [{"name": "ATLAS GAS"}, {"is_gas_carrier": True}])
def test_gas_carriers_borrow_nothing(fields):
    assert fetcher.changes_for_vessel(_ship(**fields), None, _sisters())["dwt_source"] is None


@pytest.mark.parametrize(
    "entry, source",
    [
        (RegistryEntry(9100000, "Oil Products Tanker", 47_000, 29_000), "registry"),
        (RegistryEntry(9100000, "Oil Products Tanker", None, 29_000), "gross_tonnage"),
    ],
)
def test_the_ships_own_figure_replaces_a_borrowed_one(entry, source):
    ship = _ship(imo=9100000, dwt=50_000.0, dwt_source="sister_ships")

    assert fetcher.changes_for_vessel(ship, entry, _sisters())["dwt_source"] == source


def test_a_borrowed_figure_goes_when_the_sisters_no_longer_match():
    changes = fetcher.changes_for_vessel(_ship(dwt=50_000.0, dwt_source="sister_ships"), None, SisterShips())

    assert (changes["dwt"], changes["dwt_source"]) == (estimate_dwt_from_dimensions(183.0, 32.0), None)


def test_a_feed_figure_replaces_a_borrowed_one_but_a_guess_does_not():
    sql = str(_vessel_upsert([{"mmsi": 1, "dwt": 47_000.0}], {"mmsi", "dwt", "dwt_source"}).compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": False}))

    assert "vessels.dwt_source != %(dwt_source_1)s OR excluded.dwt_source IS NULL" in sql


def test_a_borrowed_figure_does_not_bring_a_river_barge_back():
    barge = dict(callsign="PH6149", imo=None, mmsi=244000001)

    assert sourced_dwt(9_000.0, "sister_ships") == 9_000 and own_dwt(9_000.0, "sister_ships") is None
    assert is_inland_tank_barge(110.0, 11.0, 90_000.0, dwt_source="sister_ships", **barge)
    assert "v.dwt_source = 'sister_ships'" in COMMERCIAL_TANKER_SQL_PREDICATE
