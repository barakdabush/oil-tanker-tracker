"""Types of the average number of ships per port and day."""

from typing import NamedTuple, Optional


class StoredCounts(NamedTuple):
    """Ships at one port at the end of a UTC day."""

    inside: int
    waiting: int


class PortDay(NamedTuple):
    port_id: int
    inside_avg: Optional[float]  # None: the history does not agree with the stored count
    waiting_avg: Optional[float]
    at_midnight: StoredCounts  # Worked out from the history
    stored: StoredCounts
