"""Pydantic schemas for the on-demand vessel journey analysis."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class JourneyEncounter(BaseModel):
    partner_mmsi: int
    partner_name: Optional[str] = None
    partner_dwt: Optional[float] = None
    partner_sanctioned: bool = False
    start_time: datetime
    end_time: datetime
    # transfer: draft shows oil moved; possible: side by side, no proof;
    # supply: small partner, likely refuelling; moored: neighbouring jetty berths.
    verdict: Literal["transfer", "possible", "supply", "moored"]
    cargo_from_mmsi: Optional[int] = None
    estimated_volume_barrels: Optional[float] = None
    draft_change: Optional[float] = None
    partner_draft_change: Optional[float] = None
    confidence: float


class JourneyStep(BaseModel):
    kind: Literal["stop", "sail"]
    start_time: datetime
    end_time: datetime
    load: Literal["loaded", "empty", "unknown"] = "unknown"
    # stop
    place: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    draft_in: Optional[float] = None
    draft_out: Optional[float] = None
    encounters: list[JourneyEncounter] = []
    # sail
    distance_nm: Optional[float] = None
    silent_hours: Optional[float] = None
    from_place: Optional[str] = None
    to_place: Optional[str] = None


class VesselJourneyResponse(BaseModel):
    mmsi: int
    name: Optional[str] = None
    destination: Optional[str] = None
    sanctioned: bool = False
    days: int
    steps: list[JourneyStep]


class JourneyEndpoint(BaseModel):
    """Where a ship's voyage around a transfer began or ends, and how we know."""

    # source: loaded (recorded loading call), departed (last stop), first_seen (track start)
    # source, local: every known stop is near the transfer
    # destination: unloaded (recorded call), next_stop, arrived or declared (AIS destination)
    # destination, reports: AIS text that is not a port, such as "FOR ORDERS"
    basis: Literal[
        "loaded", "departed", "first_seen", "local", "unloaded", "next_stop", "arrived", "declared", "reports"
    ]
    place: str
    time: Optional[datetime] = None  # an estimate (ETA) when basis is "declared"
    remaining_nm: Optional[float] = None


class STSJourneyShip(BaseModel):
    mmsi: int
    name: Optional[str] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None
    sanctioned: bool = False
    role: Optional[Literal["giver", "receiver"]] = None
    source: Optional[JourneyEndpoint] = None
    destination: Optional[JourneyEndpoint] = None
    draft_static: bool = False  # Same draft in the whole period: probably never updated
    draft_before: Optional[float] = None
    draft_after: Optional[float] = None
    fill_before: Optional[float] = None  # 0 empty .. 1 full
    fill_after: Optional[float] = None
    barrels_before: Optional[float] = None
    barrels_after: Optional[float] = None
    load_before: Literal["loaded", "empty", "unknown"] = "unknown"
    load_after: Literal["loaded", "empty", "unknown"] = "unknown"
    steps_before: list[JourneyStep]
    steps_after: list[JourneyStep]


class STSJourneyFlow(BaseModel):
    """What the meeting was probably for, and why we think so."""

    kind: Literal["fuel_supply", "storage", "cargo", "unknown"]
    from_mmsi: Optional[int] = None
    confidence: Optional[Literal["high", "medium"]] = None
    reasons: list[str] = []


class STSJourneyMeeting(BaseModel):
    start_time: datetime
    end_time: datetime
    ongoing: bool
    place: Optional[str] = None
    flow: STSJourneyFlow
    estimated_volume_barrels: Optional[float] = None
    confidence: Optional[float] = None


class STSJourneyResponse(BaseModel):
    event_id: UUID
    days: int
    meeting: STSJourneyMeeting
    ships: list[STSJourneyShip]  # vessel A, then vessel B
