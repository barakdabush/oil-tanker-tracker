"""Vessel-related Pydantic schemas."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class VesselBase(BaseModel):
    mmsi: int
    name: Optional[str] = None
    ship_type: Optional[int] = None
    flag: Optional[str] = None
    length: Optional[float] = None
    beam: Optional[float] = None
    draft: Optional[float] = None
    dwt: Optional[float] = None
    destination: Optional[str] = None


class VesselResponse(VesselBase):
    imo: Optional[int] = None
    callsign: Optional[str] = None
    eta: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    last_lat: Optional[float] = None
    last_lon: Optional[float] = None
    last_speed: Optional[float] = None
    last_course: Optional[float] = None
    last_source: Optional[str] = None
    operational_state: Optional[str] = None
    state_reason: Optional[str] = None
    state_since: Optional[datetime] = None
    current_port_id: Optional[int] = None
    current_port_name: Optional[str] = None
    cargo_status: Optional[str] = None
    is_sanctioned: bool = False
    sanctions_program: Optional[str] = None
    resolved_locode: Optional[str] = None
    resolved_destination_name: Optional[str] = None
    schedule_status: Optional[str] = None
    delay_hours: Optional[float] = None
    calculated_eta: Optional[datetime] = None
    remaining_distance_nm: Optional[float] = None
    # Best available ETA: the AIS-reported one if it looks valid, else the computed one.
    effective_eta: Optional[datetime] = None
    eta_source: Optional[str] = None  # reported | calculated | none
    eta_is_stale: bool = False
    # registry | us_fleet_list | hormuz_now | gross_tonnage (an estimate); None = unknown, and so is dwt
    dwt_source: Optional[str] = None
    # Estimated oil on board in tonnes, with a range; 0 when empty; None without a sourced dwt or for gas
    cargo_tonnes: Optional[float] = None
    cargo_tonnes_low: Optional[float] = None
    cargo_tonnes_high: Optional[float] = None
    cargo_fill: Optional[float] = None  # 0..1 of a full load
    # Low-confidence cargo guess when cargo_status is unknown (never overrides it).
    cargo_inferred: Optional[str] = None
    cargo_inference_basis: Optional[str] = None

    class Config:
        from_attributes = True


class VesselListResponse(BaseModel):
    vessels: list[VesselResponse]
    total: int


class PositionResponse(BaseModel):
    time: datetime
    mmsi: int
    latitude: float
    longitude: float
    speed: Optional[float] = None
    course: Optional[float] = None
    heading: Optional[float] = None
    draft: Optional[float] = None
    source: Optional[str] = None

    class Config:
        from_attributes = True


class TrailResponse(BaseModel):
    mmsi: int
    positions: list[PositionResponse]


class VesselReplayTrack(BaseModel):
    mmsi: int
    name: Optional[str] = None
    ship_type: Optional[int] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None
    dwt_source: Optional[str] = None
    operational_state: Optional[str] = None
    is_sanctioned: bool = False
    # Compact tuples: [epoch_sec, lat, lon, speed_kn_or_null, course_deg_or_null]
    points: list[list[Optional[float]]]


class VesselReplayResponse(BaseModel):
    start_time: datetime
    end_time: datetime
    hours: float
    bbox: dict[str, float]
    vessel_count: int
    total_points: int
    truncated: bool = False
    spoofed_points_filtered: int = 0
    vessels: list[VesselReplayTrack]

