"""Barrels loaded per tanker per day, on ships whose true flow is known."""

from datetime import date, timedelta

import pytest

from app.utils.oil_flow import ShipSpec, capacity_of
from app.utils.oil_flow_spans import barrels_on_board, pooled, ship_activity

START = date(2026, 9, 1)
SUEZMAX = ShipSpec(1, 274.0, 48.0, 158_000.0, None, None)
LADEN, BALLAST = 16.0, 9.5


def _voyages(days: int, cycle: int = 40, heard=lambda day: True) -> list[tuple[date, float]]:
    """Laden for half a cycle, then empty for the other half."""
    return [
        (START + timedelta(days=n), LADEN if n % cycle < cycle // 2 else BALLAST) for n in range(days) if heard(n)
    ]


@pytest.mark.parametrize("heard", [lambda day: True, lambda day: day % 20 in (0, 1, 18, 19)])
def test_flow_is_right_whether_or_not_the_ship_is_heard_at_sea(heard):
    activity = ship_activity(SUEZMAX, _voyages(121, heard=heard))

    assert activity.barrels_moved / activity.ship_days == pytest.approx(barrels_on_board(SUEZMAX, LADEN) / 40, rel=0.03)
    assert activity.barrels_moved / activity.barrel_days == pytest.approx(1 / 20, rel=0.06)


def test_ballast_water_is_not_oil():
    assert barrels_on_board(SUEZMAX, BALLAST) == 0
    assert barrels_on_board(SUEZMAX, LADEN) > 0.8 * capacity_of(SUEZMAX)


def test_a_draft_that_is_never_updated_says_nothing():
    honest = ship_activity(SUEZMAX, _voyages(121))
    stale = ship_activity(SUEZMAX, [(START + timedelta(days=n), LADEN) for n in range(121)])

    assert stale.is_stale
    assert pooled([honest, stale]) == pooled([honest])


def test_a_typing_error_on_a_crude_ship_is_no_voyage():
    drafts = [(START, LADEN), (START + timedelta(days=1), BALLAST), (START + timedelta(days=2), LADEN)]

    assert ship_activity(SUEZMAX, drafts).changes == 0


def test_a_silence_that_can_hide_a_voyage_is_left_out():
    assert ship_activity(SUEZMAX, [(START, LADEN), (START + timedelta(days=31), BALLAST)]).ship_days == 0
