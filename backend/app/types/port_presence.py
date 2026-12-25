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
    at_midnight: ShipsInPort
    stored: ShipsInPort  # Counted at midnight at the time


class PortDay(NamedTuple):
    """What is stored for one port and day."""

    port_id: int
    average: Optional[ShipsInPort]
    source: str
