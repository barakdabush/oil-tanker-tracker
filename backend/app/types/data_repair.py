"""Types of the one-time repair of stored drafts."""

from datetime import datetime
from typing import NamedTuple, Optional


class PositionChunk(NamedTuple):
    """A part of `vessel_positions`, as TimescaleDB stores it."""

    name: Optional[str]  # None without TimescaleDB
    start: datetime
    end: datetime
    compressed: bool


class DraftFix(NamedTuple):
    """What to store instead of ``stored`` in every position of this ship that has it."""

    mmsi: int
    stored: float
    correct: Optional[float]
