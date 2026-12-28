"""Barrels of a port call, and the draft that a crew reports late."""

from types import SimpleNamespace

import pytest

from app.services.cargo_detector import CargoDetector
from app.utils.cargo import estimate_cargo_moved, estimate_cargo_volume, estimate_laden_barrels_from_dwt
from app.utils.port_calls import CallDrafts, pick_departure_draft

AFRAMAX = dict(own_empty_draft=None, own_full_draft=None, length_m=250.0, beam_m=44.0, dwt=115_000.0)
SHIP = SimpleNamespace(
    name="ATLAS", length=250.0, beam=44.0, dwt=115_000.0, own_empty_draft=None, own_full_draft=None, max_draft=None,
    is_gas_carrier=False,
)


def _picked(before, after, at_berth=None, late=()):
    return pick_departure_draft(
        CallDrafts(before, after, at_berth, late), 0.5, lambda a, b: CargoDetector._is_surely_cargo(SHIP, a, b)
    )


def test_ballast_water_pumped_out_while_loading_is_cargo_too():
    moved = estimate_cargo_moved(8.5, 13.7, **AFRAMAX)

    assert moved > 1.7 * estimate_cargo_volume(250.0, 44.0, 5.2)
    assert moved <= estimate_laden_barrels_from_dwt(115_000.0)
    assert estimate_cargo_moved(13.7, 8.5, **AFRAMAX) == moved


def test_a_ship_that_was_already_laden_took_only_what_the_draft_shows():
    assert estimate_cargo_moved(12.5, 13.7, **AFRAMAX) == estimate_cargo_volume(250.0, 44.0, 1.2)


def test_more_draft_is_never_less_cargo_and_no_step_is_large():
    moved = [estimate_cargo_moved(8.5, 9.0 + n / 10, **AFRAMAX) for n in range(50)]

    assert moved == sorted(moved)
    assert max(b - a for a, b in zip(moved, moved[1:])) < 0.1 * estimate_laden_barrels_from_dwt(115_000.0)


def test_a_gas_carrier_is_weighed_by_the_change_of_the_draft_only():
    assert estimate_cargo_moved(8.5, 12.2, **AFRAMAX, is_gas_carrier=True) == estimate_cargo_volume(250.0, 44.0, 3.7)


@pytest.mark.parametrize(
    "drafts, picked",
    [
        (dict(before=8.5, after=13.0, late=(9.0,)), 13.0),  # in time
        (dict(before=8.5, after=8.5, late=(8.5, 13.5)), 13.5),  # reported days later
        (dict(before=8.5, after=None, late=(13.5,)), 13.5),
        (dict(before=8.5, after=None, at_berth=13.5), 13.5),  # silent once she sailed
        (dict(before=8.5, after=None, at_berth=8.5), None),  # silent, so unknown and not "no cargo"
        (dict(before=8.0, after=8.0, late=(9.4,)), 8.0),  # more ballast for bad weather
        (dict(before=None, after=8.5, late=(13.5,)), 8.5),
    ],
)
def test_which_draft_a_ship_left_with(drafts, picked):
    assert _picked(**{"after": None, **drafts}) == picked
