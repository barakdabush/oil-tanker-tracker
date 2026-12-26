"""Types of the average number of ships per port and day."""

from typing import NamedTuple, Optional

HISTORY = "history"  # Every change of state of the ships
REPLAY = "replay"  # Stored positions at eight moments of the day, with the port areas of today
UNKNOWN = "unknown"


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


class PortDay(NamedTuple):
    """What is stored for one port and day."""

    port_id: int
    average: Optional[ShipsInPort]
    source: str


class UsualShips(NamedTuple):
    """What is usual at one port, from its known finished days. None: too little history."""

    days: int  # Known days in the last 90
    average_inside: Optional[float]  # Last 30 days
    berth_capacity: Optional[int]  # Ships inside on a busy day
    most_ships: Optional[float]  # Inside and waiting together, on the busiest day
    recent_days: int  # Known days in the last 7
    recent_inside: Optional[float]  # Median of those days
    recent_waiting: Optional[float]
