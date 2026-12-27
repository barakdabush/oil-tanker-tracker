"""Types of the average number of ships per port and day."""

from datetime import date
from typing import NamedTuple, Optional

HISTORY = "history"  # Every change of state of the ships
REPLAY = "replay"  # Stored positions at eight moments of the day, with the port areas of today
UNKNOWN = "unknown"
LIVE = "live"  # The ships now


class ShipsInPort(NamedTuple):
    """Ships at one port: a count at one moment, or an average over a day."""

    inside: float
    waiting: float


class PortHistory(NamedTuple):
    """One port on one day, from the history of states."""

    average: ShipsInPort
    at_midnight: ShipsInPort  # With inland barges, as in ``stored``
    stored: ShipsInPort  # Counted at midnight at the time
    silent_average: float = 0.0  # Ships that went silent in the port and were not heard again yet
    silent_at_midnight: int = 0  # With inland barges
    avg_wait_hours: Optional[float] = None  # Of the ships at anchor at midnight, until then
    median_wait_hours: Optional[float] = None


class PortDay(NamedTuple):
    """What is stored for one port and day."""

    port_id: int
    average: Optional[ShipsInPort]
    source: str
    avg_wait_hours: Optional[float] = None  # Only from the history
    median_wait_hours: Optional[float] = None


class UsualShips(NamedTuple):
    """What is usual at one port, from its known finished days. None: too little history."""

    days: int  # Known days in the last 90
    average_inside: Optional[float]  # Last 30 days
    berth_capacity: Optional[int]  # Ships inside on a busy day
    most_ships: Optional[float]  # Inside and waiting together, on the busiest day
    recent_days: int  # Known days in the last 7
    recent_inside: Optional[float]  # Median of those days
    recent_waiting: Optional[float]


class PortDayShips(NamedTuple):
    """One port on one known day, for the charts. The last day holds the ships now."""

    port_id: int
    day: date
    inside: float
    waiting: float
    avg_wait_hours: Optional[float]
    median_wait_hours: Optional[float]
    source: str


class WorldDay(NamedTuple):
    """All followed ports together. None: too many of them were unknown that day."""

    day: date
    inside: Optional[float]
    waiting: Optional[float]
    ports: int
    median_wait_hours: Optional[float]
