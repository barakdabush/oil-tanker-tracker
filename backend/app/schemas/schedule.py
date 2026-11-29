"""Pydantic schemas for vessel schedules, projected sea routes, and global delay analytics."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class VesselScheduleDetailResponse(BaseModel):
    mmsi: int
    vessel_name: Optional[str] = None
    raw_destination: Optional[str] = None
    resolved_locode: Optional[str] = None
    resolved_destination_name: Optional[str] = None
    resolved_country_code: Optional[str] = None
    resolved_region: Optional[str] = None
    destination_lat: Optional[float] = None
    destination_lon: Optional[float] = None
    match_method: Optional[str] = None
    match_confidence: Optional[float] = None

    reported_eta: Optional[datetime] = None
    eta_updated_at: Optional[datetime] = None
    original_eta: Optional[datetime] = None
    calculated_eta: Optional[datetime] = None
    remaining_distance_nm: Optional[float] = None
    assumed_speed_knots: Optional[float] = None
    delay_hours: Optional[float] = None
    eta_slippage_hours: Optional[float] = None
    schedule_status: str = "unmapped"

    route_type: Optional[str] = None
    route_geojson: Optional[list[list[float]]] = None  # [[lat, lon], ...]
    evaluated_at: Optional[datetime] = None


class RegionalDelayStat(BaseModel):
    region: str
    total_vessels: int
    on_time_count: int
    slight_delay_count: int
    delayed_count: int
    overdue_count: int
    on_time_pct: float
    avg_delay_hours: Optional[float] = None
    delayed_dwt: float = 0.0


class GlobalScheduleSummaryResponse(BaseModel):
    total_active_vessels: int
    evaluated_vessels: int
    on_time_count: int
    slight_delay_count: int
    delayed_count: int
    overdue_count: int
    arrived_count: int
    for_orders_count: int
    stale_eta_count: int
    unmapped_count: int
    on_time_pct: float
    delayed_pct: float
    avg_delay_hours: Optional[float] = None
    delayed_dwt_total: float = 0.0
    by_region: list[RegionalDelayStat] = []


class PortDelayStat(BaseModel):
    locode: str
    port_name: str
    country_code: str
    region: str
    latitude: float
    longitude: float
    inbound_vessels: int
    on_time_count: int
    delayed_count: int
    delayed_pct: float
    avg_delay_hours: Optional[float] = None
    total_dwt: float = 0.0


class DelayedVesselItem(BaseModel):
    mmsi: int
    name: Optional[str] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None
    cargo_status: Optional[str] = None
    operational_state: Optional[str] = None
    last_lat: Optional[float] = None
    last_lon: Optional[float] = None
    last_speed: Optional[float] = None
    raw_destination: Optional[str] = None
    resolved_locode: Optional[str] = None
    resolved_destination_name: Optional[str] = None
    resolved_region: Optional[str] = None
    schedule_status: str
    reported_eta: Optional[datetime] = None
    original_eta: Optional[datetime] = None
    calculated_eta: Optional[datetime] = None
    remaining_distance_nm: Optional[float] = None
    delay_hours: Optional[float] = None
    eta_slippage_hours: Optional[float] = None


class DelayedVesselListResponse(BaseModel):
    vessels: list[DelayedVesselItem]
    total: int
