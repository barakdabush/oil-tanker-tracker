"""Types of how the tankers moved on one day."""

from typing import NamedTuple, Optional


class ShipDay(NamedTuple):
    """One ship on one UTC day."""

    hours_known: int  # Hours of the day with at least one known speed
    hours_moving: int
    moving_speed: Optional[float]  # Knots, average of the hours in which it moved
    cargo: str  # laden | ballast | unknown

    @property
    def moves(self) -> bool:
        return self.hours_moving > 0 and 2 * self.hours_moving >= self.hours_known


class FleetMovement(NamedTuple):
    """All ships of one day. None: unknown, or too few ships to say."""

    ships_heard: Optional[int]
    ships_moving: Optional[int]
    moving_share_pct: Optional[float]
    moving_speed_kn: Optional[float]
    loaded_ships_moving: Optional[int]
    loaded_speed_kn: Optional[float]
    empty_ships_moving: Optional[int]
    empty_speed_kn: Optional[float]
    # Only ships that were heard on the day before too, so a new source of positions changes nothing here
    same_ships_heard: Optional[int]
    same_ships_share_change_pts: Optional[float]
    same_ships_moving: Optional[int]
    same_ships_speed_change_kn: Optional[float]
