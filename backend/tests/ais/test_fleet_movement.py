"""How the fleet moves on one day, from the ships of that day and of the day before."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import fleet_movement
from app.services.fleet_movement import MIN_SHIPS, FleetMovementRecorder, coverage_steps, sum_up
from app.types.fleet_movement import ShipDay


def fleet(first: int, count: int, knots=12.0, cargo="unknown", hours=10) -> dict[int, ShipDay]:
    moving = 0 if knots is None else hours
    return {first + n: ShipDay(hours, moving, knots, cargo) for n in range(count)}


def test_ships_at_rest_do_not_lower_the_speed():
    sailing = fleet(1, 150)
    alone, with_a_new_port = sum_up(sailing, {}), sum_up(sailing | fleet(1000, 2000, None), {})
    assert alone.moving_speed_kn == with_a_new_port.moving_speed_kn == 12.0
    assert (alone.moving_share_pct, with_a_new_port.moving_share_pct) == (100.0, 7.0)


def test_a_new_source_does_not_change_the_ships_that_we_heard_before():
    before = fleet(1, 200, 12.0) | fleet(500, 100, None)
    now = fleet(1, 200, 11.5) | fleet(500, 100, None) | fleet(5000, 3000, None) | fleet(9000, 300, 6.0)
    movement = sum_up(now, before)
    assert (movement.same_ships_heard, movement.same_ships_moving) == (300, 200)
    assert movement.same_ships_speed_change_kn == -0.5
    assert movement.same_ships_share_change_pts == 0.0
    assert movement.moving_speed_kn < 9  # What a chart without this would show as news


@pytest.mark.parametrize("known, moving, moves", [(10, 5, True), (10, 4, False), (1, 1, True), (10, 0, False), (0, 0, False)])
def test_a_ship_moves_when_it_sails_half_of_the_hours(known, moving, moves):
    assert ShipDay(known, moving, 10.0 if moving else None, "unknown").moves is moves


def test_unknown_cargo_is_neither_loaded_nor_empty():
    movement = sum_up(fleet(1, 120, 11.0, "laden") | fleet(500, 110, 13.0, "ballast") | fleet(900, 50, 5.0), {})
    assert (movement.loaded_ships_moving, movement.loaded_speed_kn) == (120, 11.0)
    assert (movement.empty_ships_moving, movement.empty_speed_kn) == (110, 13.0)
    assert movement.ships_moving == 280


def test_no_number_from_too_few_ships():
    movement = sum_up(fleet(1, MIN_SHIPS, 11.0) | fleet(500, MIN_SHIPS - 1, 13.0, "ballast"), fleet(1, MIN_SHIPS - 1))
    assert movement.moving_speed_kn is not None
    assert movement.empty_speed_kn is movement.same_ships_speed_change_kn is movement.same_ships_share_change_pts is None
    few = sum_up(fleet(1, MIN_SHIPS - 1), fleet(1, 300))
    assert few.ships_heard == MIN_SHIPS - 1 and set(few[1:]) == {None}
    assert set(sum_up({}, {})) == {None}


def test_a_ship_without_a_known_speed_is_heard_but_not_at_rest():
    silent = {n: ShipDay(0, 0, None, "unknown") for n in range(9000, 9100)}
    movement = sum_up(fleet(1, 100) | silent, silent)
    assert (movement.ships_heard, movement.moving_share_pct, movement.same_ships_heard) == (200, 100.0, None)


def test_coverage_steps():
    december = {date(2026, 12, day): ships for day, ships in {
        1: 1000, 2: 1100, 3: 1330, 4: None, 5: 1330, 6: 1330, 7: 1000, 8: 0, 9: 1000,
    }.items()}
    assert {day.day for day in coverage_steps(december)} == {3, 5, 7, 9}


async def test_a_day_that_fails_does_not_hold_up_the_older_days(monkeypatch):
    days = [date(2026, 12, day) for day in (3, 2, 1)]
    stored = []

    async def record(_session, day, _known):
        if day == days[1]:
            raise TimeoutError("canceling statement due to statement timeout")
        stored.append(day)
        return sum_up({}, {})

    monkeypatch.setattr(fleet_movement, "async_session", MagicMock())
    monkeypatch.setattr(fleet_movement, "missing_days", AsyncMock(return_value=days))
    monkeypatch.setattr(fleet_movement, "record_day", record)
    monkeypatch.setattr(fleet_movement, "busy_reason", lambda: None)
    monkeypatch.setattr(fleet_movement, "PAUSE_BETWEEN_DAYS_SECONDS", 0)
    assert await FleetMovementRecorder().record_missing_days() == 2
    assert stored == [days[0], days[2]]
