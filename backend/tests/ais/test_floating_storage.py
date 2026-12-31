"""Which ships and places count as floating storage. The ships and places are real, of 30 December 2026."""

from types import SimpleNamespace

import pytest

from app.services.floating_storage import can_store_oil, is_storage_place


def _ship(dwt, length, beam, name="SHIP", draft=16.0, is_gas_carrier=None):
    return SimpleNamespace(name=name, dwt=dwt, length=length, beam=beam, max_draft=draft, is_gas_carrier=is_gas_carrier)


@pytest.mark.parametrize("ship, expected", [
    (_ship(317_700, 333, 60), True),
    (_ship(106_750, 244, 42), True),
    (_ship(None, 333, 60), True),  # Its size is estimated from the hull
    (_ship(49_994, 185, 32), False),
    (_ship(4_200, 75, 15), False),  # A fuel barge
    (_ship(None, 145, 23), False),
    (_ship(None, None, None), False),  # Nothing known about its size
    (_ship(93_764, 297, 46, "FLEX VIGILANT", 11.6), False),  # LNG, by its hull
    (_ship(93_764, 297, 46, is_gas_carrier=True), False),
], ids=str)
def test_only_large_oil_tankers_store_oil(ship, expected):
    assert can_store_oil(ship) is expected


@pytest.mark.parametrize("place, expected", [
    ((1.2519, 103.5739), True),  # Storage ships off Tanjung Pelepas
    ((1.2761, 103.4322), True),
    ((50.5689, -2.3764), True),  # Lyme Bay
    ((0.0, -30.0), True),
    ((59.896, 10.735), False),  # At a berth in Oslo
    ((42.752, 133.005), False),  # Kozmino
    ((1.0827, 104.2096), False),  # Tanjung Uban
    ((None, 103.5), False),
], ids=str)
def test_a_ship_in_a_port_that_we_do_not_track_is_no_storage(place, expected):
    assert is_storage_place(*place) is expected
