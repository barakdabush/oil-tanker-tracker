"""Types of the time that a ship lies in a port, also through a silence."""

from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple, Optional


@dataclass(frozen=True)
class HeardInterval:
    """One row of `vessel_state_history`: what we heard, and where the ship was when the state began.

    For a silence that is the last place where it was heard."""

    state: str
    port_id: Optional[int]
    started_at: datetime
    ended_at: Optional[datetime]  # None while the state is still current
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class Lying(NamedTuple):
    """Since when a ship lies at a port in one state. For a silence: the port and state it was in all the time."""

    port_id: int
    state: str
    since: datetime
    since_known: bool  # False: it lies there at least since then


class Stay(NamedTuple):
    """One visit to a port, from its first berth on."""

    port_id: int
    arrival_time: datetime
    arrival_known: bool
    berth_start: datetime
    wait_known: bool  # Arrival and berth were both heard
    departure_time: Optional[datetime]  # None: still there, or not known yet
    departure_known: bool

    @property
    def wait_hours(self) -> float:
        return round((self.berth_start - self.arrival_time).total_seconds() / 3600.0, 2)
