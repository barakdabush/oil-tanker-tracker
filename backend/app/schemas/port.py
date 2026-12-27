"""Port-related Pydantic schemas."""

import datetime
from typing import Optional

from pydantic import BaseModel

from app.schemas.vessel import VesselResponse


class PortResponse(BaseModel):
    id: int
    name: str
    country: Optional[str] = None
    region: Optional[str] = None
    port_type: Optional[str] = None
    latitude: float
    longitude: float
    oil_capacity_barrels: Optional[float] = None
    max_parallel_berths: Optional[int] = None
    live_berthed_count: Optional[int] = None  # None: unknown, we hear no ships near the port
    live_waiting_count: Optional[int] = None
    avg_berthed_count: Optional[float] = None
    berth_utilization_pct: Optional[float] = None
    usage_level: Optional[str] = None
    berth_capacity_basis: Optional[str] = None  # p95_daily_berthed_90d | insufficient_history
    above_typical_peak: bool = False
    berth_boundary_geojson: Optional[dict] = None
    anchorage_boundary_geojson: Optional[dict] = None

    class Config:
        from_attributes = True


class PortListResponse(BaseModel):
    ports: list[PortResponse]
    total: int


class MedianComparison(BaseModel):
    value: Optional[float] = None
    median: Optional[float] = None
    pct_of_median: Optional[int] = None


class HoursComparison(MedianComparison):
    samples: int = 0  # calls finished in the last 7 days


class PortDayPoint(BaseModel):
    """One UTC day. Ships: the average over the day, or the ships now for today. None: unknown."""

    date: datetime.date
    inside: Optional[float] = None
    waiting: Optional[float] = None
    inbound: Optional[float] = None
    time_in_port_hours: Optional[float] = None
    wait_hours: Optional[float] = None
    time_in_port_hours_7d: Optional[float] = None
    wait_hours_7d: Optional[float] = None


class PortOverviewResponse(BaseModel):
    port_id: int
    name: str
    inside: MedianComparison
    waiting: MedianComparison
    inbound: MedianComparison
    time_in_port_hours: HoursComparison
    wait_hours: HoursComparison
    daily: list[PortDayPoint]
    vessels: list[VesselResponse]
