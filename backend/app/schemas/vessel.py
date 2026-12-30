"""Vessel-related Pydantic schemas."""

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


SanctionsListName = Literal["US", "UK"]


class SanctionMatch(BaseModel):
    """Why a ship is, or may be, on a sanctions list. On several, the surest comes first, then the US."""

    listed_by: SanctionsListName
    certain: bool  # False: only possibly the listed ship, so never "sanctioned"
    program: str  # of this list
    listed_name: str  # the name on the list, which can be an old one
    matched_on: Literal["imo", "mmsi"]
    matched_number: int
    confirmed_by: Optional[Literal["imo", "name", "callsign"]] = None  # None: the MMSI alone matches
    same_ship_mmsi: Optional[int] = None  # the other MMSI that links this ship to the list
    measures: Optional[str] = None  # what the list imposes, in its own words; None when it doesn't say
    listed_since: Optional[date] = None  # None when the list doesn't say
    also_listed: list["SanctionMatch"] = []  # the match on each other list, which can be less sure


class SanctionsListAge(BaseModel):
    """How old our copy of a sanctions list is."""

    listed_by: SanctionsListName
    ships: int
    list_date: Optional[date] = None  # the date on the list itself; the US file has none
    checked_at: datetime  # when we last saw that our copy is the newest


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
    is_sanctioned: bool = False  # surely on at least one list
    sanctions_program: Optional[str] = None  # of the first list; the others are in sanction.also_listed
    sanction: Optional[SanctionMatch] = None  # the reason; also set when it is not certain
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
    # registry | us_fleet_list | hormuz_now | gross_tonnage, sister_ships (estimates); None = unknown, and so is dwt
    dwt_source: Optional[str] = None
    # crude | product | chemical | lng | lpg | special; None = unknown
    tanker_type: Optional[str] = None
    tanker_type_source: Optional[str] = None  # registry | name | hull | hormuz_now | size (probable)
    # VLCC | Suezmax | Aframax | Panamax | MR | Handy | Small: by dwt, or by length when dwt is None
    size_class: Optional[str] = None
    last_heading: Optional[float] = None  # where the bow points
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
    also_seen_as: dict[int, str] = {}  # MMSI -> what matched the search, when not its current name or MMSI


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


class JoinedMmsi(BaseModel):
    """Another MMSI of the same ship, whose positions are part of the trail."""

    mmsi: int
    name: Optional[str] = None
    probable: bool  # joined by IMO after a silence too long to check the move


class TrailResponse(BaseModel):
    mmsi: int
    positions: list[PositionResponse]  # recorded only; each carries the MMSI it was sent under
    joined: list[JoinedMmsi] = []


class RouteLeg(BaseModel):
    """Two recorded positions with a silence between them."""

    from_lat: float = Field(ge=-90, le=90)
    from_lon: float = Field(ge=-180, le=180)
    to_lat: float = Field(ge=-90, le=90)
    to_lon: float = Field(ge=-180, le=180)
    hours: float = Field(gt=0)


class EstimatedRoutesRequest(BaseModel):
    legs: list[RouteLeg] = Field(max_length=60)


class EstimatedRoutesResponse(BaseModel):
    routes: list[Optional[list[tuple[float, float]]]]  # one per leg; None when no sea route fits


class VesselReplayTrack(BaseModel):
    mmsi: int
    name: Optional[str] = None
    ship_type: Optional[int] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None
    dwt_source: Optional[str] = None
    tanker_type: Optional[str] = None  # as in VesselResponse, and so is size_class
    size_class: Optional[str] = None
    operational_state: Optional[str] = None
    is_sanctioned: bool = False
    sanction: Optional[SanctionMatch] = None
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

