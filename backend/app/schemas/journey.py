"""Pydantic schemas for the on-demand vessel journey analysis."""

from datetime import datetime
from typing import Literal, Optional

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


class VesselJourneyResponse(BaseModel):
    mmsi: int
    name: Optional[str] = None
    destination: Optional[str] = None
    sanctioned: bool = False
    days: int
    steps: list[JourneyStep]
