"""Gas carriers are told from oil tankers by name, or by the hull of a large LNG carrier."""

import pytest

from app.utils.gas_carriers import gas_carrier_reason


@pytest.mark.parametrize("name", ["GAS VENUS", "GAZ VENTURE", "SEAGAS MAJOR", "GASLOG GREECE", "Kita LNG", "FUELNG BELLINA", "LPGC SARAH"])
def test_gas_names(name):
    assert gas_carrier_reason(name, None, None)


@pytest.mark.parametrize("name", ["BATANGAS STAR", "SUCCESSPEGASUS XXXVI", "LAS VEGAS", "GASPAR", "", None])
def test_similar_names_are_not_gas(name):
    assert gas_carrier_reason(name, 180.0, 32.0) is None


@pytest.mark.parametrize("length, beam, max_draft", [(345, 54, 9.5), (315, 50, 12.2), (295, 46, None), (46, 295, 11.5), (299, 50, 12.1)])
def test_large_lng_hulls(length, beam, max_draft):
    assert gas_carrier_reason("SHIP", length, beam, max_draft)


@pytest.mark.parametrize(
    "length, beam, max_draft",
    [(333, 60, 21.0), (274, 48, 16.0), (282, 49, 9.0), (285, 50, 8.5), (340, 56, 17.0), (228, 36, 13.3), (295, 46, 16.0), (None, None, None)],
)
def test_oil_tanker_hulls(length, beam, max_draft):
    assert gas_carrier_reason("SHIP", length, beam, max_draft) is None
