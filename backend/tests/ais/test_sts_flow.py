"""What an STS meeting was for, judged by what each ship usually does."""

import pytest

from app.types.sts import CargoAssessment, ShipMeetings
from app.utils.sts_flow import assess_flow

NO_DRAFT = CargoAssessment("unknown")


def _ship(mmsi, name, dwt, partners=(), destination=None):
    return ShipMeetings(mmsi, name, dwt, destination, tuple(partners))


BARGE = _ship(1, "MAYA COSULICH", 9_100.0, [48_000.0] * 9)
TANKER = _ship(2, "TORM HELGA", 123_800.0, [9_100.0])
STORAGE = _ship(3, "SA JEWEL", 286_000.0, [5_800.0] * 8)


def _outcome(flow):
    return flow.kind, flow.from_mmsi, flow.confidence


@pytest.mark.parametrize("pair", [(BARGE, TANKER), (TANKER, BARGE)])
def test_small_ship_that_keeps_meeting_larger_ones_supplies_fuel(pair):
    assert _outcome(assess_flow(*pair, NO_DRAFT)) == ("fuel_supply", 1, "high")


def test_floating_storage_fills_the_small_ship_not_the_other_way_round():
    small = _ship(4, "JUMA", 5_500.0, [286_000.0, 48_000.0, 48_000.0, 48_000.0])
    assert _outcome(assess_flow(STORAGE, small, NO_DRAFT)) == ("storage", 3, "medium")
    assert assess_flow(STORAGE, TANKER, NO_DRAFT).from_mmsi is None


def test_ship_that_reports_bunkering_is_a_supplier():
    vanna = _ship(5, "VANNA", 10_000.0, [8_200.0, 47_700.0], "BUNKERING")
    gant = _ship(6, "GANT", 8_200.0, [10_000.0], "KANDLA")
    assert _outcome(assess_flow(vanna, gant, NO_DRAFT)) == ("fuel_supply", 5, "medium")


def test_one_small_ship_alone_is_not_enough():
    coaster = _ship(7, "NIMBUS", 10_800.0, [15_000.0, 11_300.0, 9_100.0, 15_200.0])
    assert _outcome(assess_flow(coaster, TANKER, NO_DRAFT)) == ("unknown", None, None)


def test_two_suppliers_have_no_clear_direction():
    other = _ship(8, "SPABUNKER CUARENTA", 4_000.0, [85_000.0] * 9)
    assert assess_flow(BARGE, other, NO_DRAFT).from_mmsi is None


def test_draft_counts_only_when_it_changed():
    plain = _ship(9, "ATLAS", 300_000.0)
    assert _outcome(assess_flow(plain, TANKER, CargoAssessment("confirmed", 9, 1e6))) == ("cargo", 9, "high")
    assert _outcome(assess_flow(plain, TANKER, CargoAssessment("possible", 9, 1e6))) == ("cargo", 9, "medium")
    assert "proves nothing" in assess_flow(plain, TANKER, NO_DRAFT).reasons[-1]


def test_clues_that_disagree_give_no_direction():
    flow = assess_flow(BARGE, TANKER, CargoAssessment("possible", TANKER.mmsi, 5e4))
    assert (flow.kind, flow.from_mmsi) == ("fuel_supply", None)
    assert "disagree" in flow.reasons[-1]
