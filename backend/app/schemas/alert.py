"""Alert-related Pydantic schemas (AIS gaps, STS events)."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, computed_field

from app.utils.dark_ships import is_possibly_dark


class AISGapResponse(BaseModel):
    id: UUID
    mmsi: int
    vessel_name: Optional[str] = None
    gap_start: datetime
    gap_end: Optional[datetime] = None
    last_known_lat: Optional[float] = None
    last_known_lon: Optional[float] = None
    reappear_lat: Optional[float] = None
    reappear_lon: Optional[float] = None
    distance_jumped_km: Optional[float] = None
    status: str
    spoofing_suspected: bool = False
    near_port_on_reappear: Optional[str] = None
    silence_reason: Optional[str] = None
    motion_source: Optional[str] = None
    motion_speed_kn: Optional[float] = None
    motion_course: Optional[float] = None

    @computed_field
    @property
    def possibly_dark(self) -> bool:
        """Silent now, and since it sailed where we hear ships. A dark gap can also be a ship silent in port."""
        return is_possibly_dark(self.status, self.silence_reason)

    class Config:
        from_attributes = True


STSType = Literal["cargo", "possible_cargo", "gas", "small_visit", "fuel_supply", "storage", "unknown"]


class STSMeetingTime(BaseModel):
    start_time: datetime
    end_time: Optional[datetime] = None


# own: the draft changes belong to this meeting alone
# split: one ship met others before it reported a new draft, so its change was divided by theirs
# shared: the same, but the parts are not known, so there is no amount
DraftBasis = Literal["own", "split", "shared"]


class STSEventResponse(BaseModel):
    id: UUID
    vessel_a_mmsi: int
    vessel_b_mmsi: int
    vessel_a_name: Optional[str] = None
    vessel_b_name: Optional[str] = None
    start_time: datetime
    end_time: Optional[datetime] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    distance_from_port_km: Optional[float] = None
    vessel_a_draft_change: Optional[float] = None
    vessel_b_draft_change: Optional[float] = None
    estimated_volume_barrels: Optional[float] = None
    status: str
    confidence: Optional[float] = None
    detection_rule: Optional[str] = None
    cargo_transfer: Optional[str] = None
    cargo_from_mmsi: Optional[int] = None
    sanctioned_vessel: Optional[bool] = None
    sts_type: Optional[STSType] = None  # rules in app.utils.sts_flow
    oil_from_mmsi: Optional[int] = None  # who gave oil according to that type; None when unclear
    meetings: list[STSMeetingTime] = []  # recorded meetings joined into this event; empty when only one
    draft_basis: Optional[DraftBasis] = None
    draft_shared_mmsi: Optional[int] = None  # the ship whose draft change covers several meetings
    meeting_id: Optional[UUID] = Field(default=None, exclude=True)

    class Config:
        from_attributes = True


class SpoofingSampleVessel(BaseModel):
    mmsi: int
    name: Optional[str] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None


class GNSSSpoofingEventResponse(BaseModel):
    id: UUID
    region_name: str
    center_lat: float
    center_lon: float
    radius_km: float = 1.5
    started_at: datetime
    last_seen_at: datetime
    ended_at: Optional[datetime] = None
    status: str
    severity: str
    peak_vessel_count: int
    total_vessel_count: int
    impacted_dwt: float = 0.0
    estimated_mbbl: float = 0.0
    sample_vessels: list[SpoofingSampleVessel] = []

    class Config:
        from_attributes = True


class GNSSSpoofingKPIs(BaseModel):
    active_zones: int = 0
    events_24h: int = 0
    events_7d: int = 0
    impacted_tankers_24h: int = 0
    impacted_tankers_7d: int = 0
    impacted_dwt_24h: float = 0.0
    impacted_dwt_7d: float = 0.0
    estimated_mbbl_24h: float = 0.0
    peak_severity_24h: str = "none"  # none, moderate, high, severe
    trend_7d: str = "stable"  # escalating, stable, subsiding
    most_affected_region: Optional[str] = None


class GNSSSpoofingOverviewResponse(BaseModel):
    kpis: GNSSSpoofingKPIs
    events: list[GNSSSpoofingEventResponse]

