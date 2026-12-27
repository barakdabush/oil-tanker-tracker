"""Chokepoint-related Pydantic schemas."""

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel

from app.schemas.vessel import VesselReplayTrack


class ChokepointResponse(BaseModel):
    id: int
    name: str
    region: Optional[str] = None
    avg_daily_oil_flow_mbd: Optional[float] = None
    congestion_threshold: Optional[int] = None
    current_vessel_count: Optional[int] = None  # Tankers that passed; None where we hear no ships
    congestion_status: Optional[str] = "normal"
    boundary_geojson: Optional[dict] = None
    gate_line_geojson: Optional[dict] = None

    class Config:
        from_attributes = True


class ChokepointTransitResponse(BaseModel):
    chokepoint_id: int
    mmsi: int
    passed_at: datetime
    inward: bool
    silence_hours: float  # Not heard for so long around the passage
    draft: Optional[float]
    cargo_status: str

    class Config:
        from_attributes = True


TrafficLevel = Literal["far_below", "below", "normal", "above", "unknown"]


class Last24Hours(BaseModel):
    inward: int = 0
    outward: int = 0
    loaded: int = 0
    empty: int = 0
    cargo_unknown: int = 0


class OwnTraffic(BaseModel):
    """Ships we heard on both sides of the line: a minimum. ``per_day`` is the average of the last 7 full days."""

    last_24_hours: Last24Hours
    per_day: Optional[float]
    is_minimum: bool  # "At least": we cannot say that we would have heard every ship
    inward_per_day: float
    outward_per_day: float
    normal_per_day: Optional[float]
    level: TrafficLevel


class PortWatchTraffic(BaseModel):
    """The satellite count of IMF PortWatch. ``per_day`` is the average of the 7 days up to ``last_day``."""

    last_day: date
    per_day: Optional[float]
    normal_per_day: Optional[float]
    year_ago_per_day: Optional[float]
    level: TrafficLevel


class ChokepointTraffic(BaseModel):
    id: int
    name: str
    region: Optional[str]
    oil_reason: Optional[str]
    inward_label: Optional[str]
    outward_label: Optional[str]
    hearing: Literal["good", "part", "none"]
    level: TrafficLevel
    level_source: Optional[Literal["own", "portwatch"]]
    level_against: Optional[Literal["normal", "year_ago"]]
    own: Optional[OwnTraffic]  # None where we hear no ships
    portwatch: Optional[PortWatchTraffic]


class ChokepointDay(BaseModel):
    day: date
    inward: Optional[int]  # None: we heard no ships that day
    outward: Optional[int]
    portwatch: Optional[int]


class ChokepointHistoryResponse(BaseModel):
    id: int
    name: str
    inward_label: Optional[str]
    outward_label: Optional[str]
    days: list[ChokepointDay]


class CountedPassage(BaseModel):
    mmsi: int
    passed_at: datetime
    inward: bool
    silence_hours: float  # Not heard for so long around the line, so the time is worked out


class ChokepointReplay(BaseModel):
    """What one count is made of: the line, the passages in the window and the tracks of those ships."""

    id: int
    name: str
    inward_label: Optional[str]
    outward_label: Optional[str]
    line: list[tuple[float, float]]  # (lat, lon)
    inward_side: tuple[float, float]  # (lat, lon) on the side a ship goes "in" to
    outward_side: tuple[float, float]
    start_time: datetime
    end_time: datetime
    few_heard: bool  # Too few ships were heard near the line to trust that these are all
    passages: list[CountedPassage]
    vessels: list[VesselReplayTrack]
