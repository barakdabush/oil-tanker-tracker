"""Types of the count of ships that pass a chokepoint."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import NamedTuple, Optional

from shapely.geometry import Polygon


class ShipPosition(NamedTuple):
    time: datetime
    lat: float
    lon: float
    draft: Optional[float] = None


@dataclass(frozen=True)
class PassageLine:
    """A line over the water from coast to coast. A ship goes "in" when it crosses to the left of it."""

    chokepoint_id: int
    points: tuple[tuple[float, float], ...]  # (lon, lat)
    # The sea behind the line, when the line is its only way in. Then a ship that was silent for
    # longer still passed the line if it is heard on the other side.
    sea: Optional[Polygon] = None
    # Another way out of that sea leads here, so a ship heard here tells nothing about the line
    other_exit: Optional[Polygon] = None
    max_silence_hours: float = 24.0


class Passage(NamedTuple):
    chokepoint_id: int
    passed_at: datetime  # Worked out between the last position before the line and the first after it
    inward: bool
    silence_hours: float  # Between those two positions
    draft: Optional[float]


class OwnCount(NamedTuple):
    """What our own count of a chokepoint is worth."""

    hearing: str  # "good" | "part" | "none"
    known_days: frozenset[date]  # Full days with a number. Any other day is unknown, not 0
    is_minimum: bool  # Too few ships near the line to say that we would have heard them all


class Verdict(NamedTuple):
    """What to tell the customer about a chokepoint, and what it rests on."""

    level: str
    source: Optional[str]  # "own" | "portwatch"
    against: Optional[str]  # "normal" | "year_ago"


class TrafficComparison(NamedTuple):
    """The last 7 days against the normal level of the same source."""

    per_day: Optional[float]
    normal_per_day: Optional[float]
    level: str  # "far_below" | "below" | "normal" | "above" | "unknown"
