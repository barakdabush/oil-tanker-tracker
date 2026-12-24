"""Each rule that gives an STS meeting its type, and the limits between them."""

import pytest

from app.types.sts import CargoAssessment, ShipMeetings
from app.utils.sts_flow import assess_flow

NO_DRAFT = CargoAssessment("unknown")


def _ship(mmsi, name, dwt, partners=()):
    return ShipMeetings(mmsi, name, dwt, tuple(partners))


def _gave(ship, transfer="confirmed"):
    return CargoAssessment(transfer, ship.mmsi, 5e4)


BARGE = _ship(1, "MAYA COSULICH", 9_100.0, [48_000.0] * 9)
TANKER = _ship(2, "TORM HELGA", 123_800.0, [9_100.0])
STORAGE = _ship(3, "SA JEWEL", 286_000.0, [5_800.0] * 8)
ATLAS = _ship(4, "ATLAS", 300_000.0)
COASTER = _ship(5, "NIMBUS", 12_000.0, [15_000.0, 11_300.0, 9_100.0, 15_200.0])


def _outcome(ship_a, ship_b, cargo=NO_DRAFT):
    flow = assess_flow(ship_a, ship_b, cargo)
    assert assess_flow(ship_b, ship_a, cargo).kind == flow.kind  # The order of the ships never matters
    return flow.kind, flow.from_mmsi, flow.confidence


def test_storage_fills_small_tankers_even_ones_that_act_as_barges():
    juma = _ship(6, "JUMA", 5_500.0, [286_000.0, 48_000.0, 48_000.0, 48_000.0])
    assert _outcome(STORAGE, juma) == ("storage", 3, "medium")
    assert _outcome(STORAGE, juma, _gave(juma)) == ("storage", None, "medium")
    assert _outcome(STORAGE, TANKER) == ("storage", None, "medium")
    assert _outcome(STORAGE, TANKER, _gave(TANKER)) == ("storage", 2, "high")


@pytest.mark.parametrize(
    "dwt, small_partners, kind", [(100_000, 5, "storage"), (99_999, 5, "possible_cargo"), (100_000, 4, "possible_cargo")]
)
def test_storage_limits(dwt, small_partners, kind):
    assert _outcome(_ship(7, "HULL", dwt, [12_000.0] * small_partners), TANKER)[0] == kind


def test_fuel_barge_supplies_the_other_ship():
    assert _outcome(BARGE, TANKER) == ("fuel_supply", 1, "high")
    assert _outcome(BARGE, _ship(8, "BC MIKLAGARD", 8_400.0)) == ("fuel_supply", 1, "medium")
    assert _outcome(_ship(9, "SPABUNKER 40", 4_000.0), TANKER) == ("fuel_supply", 9, "medium")


@pytest.mark.parametrize(
    "dwt, partners, kind",
    [(12_000, [18_000] * 3, "fuel_supply"), (12_000, [18_000] * 2, "unknown"), (12_000, [17_999] * 3, "unknown"),
     (12_001, [48_000] * 9, "possible_cargo")],
)
def test_fuel_barge_limits(dwt, partners, kind):
    assert _outcome(_ship(10, "HULL", dwt, partners), _ship(2, "MEDIUM", 48_000.0))[0] == kind


@pytest.mark.parametrize(
    "visitors, days, kind", [(3, 5.0, "storage"), (2, 5.0, "small_visit"), (3, 4.9, "small_visit")]
)
def test_parked_giant_is_storage_with_fewer_visitors(visitors, days, kind):
    here = (5_800.0,) * visitors
    giant = ShipMeetings(20, "EM SPLENDOUR", 299_400.0, here, here, days)
    assert _outcome(giant, _ship(21, "SEA LOYALTY", 11_400.0))[0] == kind


@pytest.mark.parametrize("dwt, kind", [(120_000, "small_visit"), (119_999, "unknown")])
def test_small_visit_needs_ten_times_the_size(dwt, kind):
    assert _outcome(_ship(22, "GIANT", dwt), COASTER) == (kind, None, None)


def test_two_barges_or_a_barge_that_received_are_unknown():
    assert _outcome(BARGE, _ship(11, "SPABUNKER 40", 4_000.0, [85_000.0] * 9)) == ("unknown", None, None)
    assert _outcome(BARGE, TANKER, _gave(TANKER)) == ("unknown", None, None)


def test_cargo_needs_a_draft_change():
    assert _outcome(ATLAS, TANKER, _gave(ATLAS)) == ("cargo", 4, "high")
    assert _outcome(ATLAS, TANKER, _gave(ATLAS, "possible")) == ("cargo", 4, "medium")
    assert _outcome(ATLAS, TANKER) == ("possible_cargo", None, None)


def test_small_ship_without_a_role_is_cargo_only_when_both_drafts_moved():
    assert _outcome(COASTER, TANKER, _gave(COASTER)) == ("cargo", 5, "high")
    assert _outcome(COASTER, TANKER, _gave(TANKER, "possible")) == ("small_visit", None, None)
    assert _outcome(COASTER, TANKER) == ("small_visit", None, None)


def test_unknown_size_is_unknown():
    assert _outcome(_ship(12, "GHOST", None), TANKER) == ("unknown", None, None)


def test_every_type_explains_itself():
    for pair in ((STORAGE, TANKER), (BARGE, TANKER), (ATLAS, TANKER), (COASTER, TANKER), (BARGE, BARGE)):
        assert "proves nothing" in assess_flow(*pair, NO_DRAFT).reasons[-1]


def test_a_gas_carrier_decides_the_type_whatever_else_fits():
    carrier = ShipMeetings(30, "ZARGA", 289_200.0, (5_800.0,) * 9, gas_reason="has the hull of an LNG carrier (345 x 54 m)")
    assert _outcome(carrier, TANKER, _gave(TANKER, "confirmed")) == ("gas", None, None)


def test_reasons_say_when_a_size_is_only_a_guess():
    guessed = ShipMeetings(1, "MAYA COSULICH", 9_100.0, (48_000.0,) * 9, dwt_is_guess=True)
    assert any("9k DWT, guessed from its length and width" in reason for reason in assess_flow(guessed, TANKER, NO_DRAFT).reasons)
    assert not any("guessed" in reason for reason in assess_flow(BARGE, TANKER, NO_DRAFT).reasons)
