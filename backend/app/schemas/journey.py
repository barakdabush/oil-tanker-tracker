"""Pydantic schemas for the on-demand vessel journey analysis."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel

from app.schemas.alert import DraftBasis, STSMeetingTime, STSType
from app.schemas.vessel import SanctionMatch, SanctionsListAge


class JourneyEncounter(BaseModel):
    partner_mmsi: int
    partner_name: Optional[str] = None
    partner_dwt: Optional[float] = None
    partner_sanctioned: bool = False
    partner_sanction: Optional[SanctionMatch] = None  # also set when it is not certain
    start_time: datetime
    end_time: datetime
    # transfer: draft shows oil moved; possible: side by side, no proof;
    # supply: small partner, likely refuelling; moored: neighbouring jetty berths.
    verdict: Literal["transfer", "possible", "supply", "moored"]
    cargo_from_mmsi: Optional[int] = None
    estimated_volume_barrels: Optional[float] = None
    draft_basis: Optional[DraftBasis] = None  # shared: the amount of this meeting alone is not known
    draft_change: Optional[float] = None
    partner_draft_change: Optional[float] = None
    confidence: float


class JourneyPassage(BaseModel):
    """A chokepoint that the ship passed, or probably passed while we could not hear it."""

    name: str
    direction: Optional[str] = None  # such as "into the Gulf"
    estimated: bool  # worked out from a likely sea route, not counted from positions near the line
    time: Optional[datetime] = None  # of a counted passage
    silent_from: Optional[datetime] = None  # an estimated passage was between these two
    silent_to: Optional[datetime] = None
    other_way_possible: bool = False  # a route around it also fits in the silent time
    or_ways: list[list[str]] = []  # the chokepoints that each such route passes instead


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
    passages: list[JourneyPassage] = []
    # sail
    distance_nm: Optional[float] = None
    silent_hours: Optional[float] = None
    from_place: Optional[str] = None
    to_place: Optional[str] = None


class OtherIdentity(BaseModel):
    """Another name or MMSI of the same ship, joined by its IMO number."""

    mmsi: int
    name: Optional[str] = None
    flag: Optional[str] = None  # country the MMSI belongs to
    first_seen: datetime
    last_seen: datetime
    newer: bool  # used after the identity shown
    source: Literal["ais", "gfw"]  # gfw: known only from Global Fishing Watch
    probable: bool = False  # joined by IMO after a silence too long to check the move


class VesselJourneyResponse(BaseModel):
    mmsi: int
    name: Optional[str] = None
    destination: Optional[str] = None
    sanctioned: bool = False
    sanction: Optional[SanctionMatch] = None  # also set when it is not certain
    days: int
    steps: list[JourneyStep]
    other_identities: list[OtherIdentity] = []  # newest first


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


class JourneyStop(BaseModel):
    place: str
    start_time: datetime
    end_time: datetime


class STSSeparation(BaseModel):
    """Distance between the two ships at one moment."""

    time: datetime
    distance_nm: float
    estimated: bool  # a ship was silent around this time


class STSSilence(BaseModel):
    """One ship stopped reporting while the other was still tracked."""

    mmsi: int
    since: datetime  # its last report
    # Until here the distances assume it stayed put; None when not known to be at rest; they stop at "since"
    assumed_until: Optional[datetime] = None


class STSJourneyShip(BaseModel):
    mmsi: int
    name: Optional[str] = None
    flag: Optional[str] = None
    dwt: Optional[float] = None
    imo: Optional[int] = None  # without it the sanctions check rests on the MMSI alone
    sanctions_program: Optional[str] = None  # of the first list; None when not surely listed
    sanction: Optional[SanctionMatch] = None  # also set when it is not certain
    role: Optional[Literal["giver", "receiver"]] = None
    source: Optional[JourneyEndpoint] = None
    destination: Optional[JourneyEndpoint] = None
    stops: list[JourneyStop] = []  # before and after the transfer, oldest first
    other_identities: list[OtherIdentity] = []  # newest first


class STSJourneyFlow(BaseModel):
    """What the meeting was probably for, and why we think so."""

    kind: STSType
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
    recordings: list[STSMeetingTime] = []  # when it was recorded in several parts
    draft_basis: Optional[DraftBasis] = None  # shared: the amount of this meeting alone is not known
    draft_shared_mmsi: Optional[int] = None


class STSJourneyResponse(BaseModel):
    event_id: UUID
    days: int
    meeting: STSJourneyMeeting
    ships: list[STSJourneyShip]  # vessel A, then vessel B
    sanctions_lists: list[SanctionsListAge] = []  # the lists that both ships were checked against
    separation: list[STSSeparation] = []  # empty when the tracks share no time
    silence: Optional[STSSilence] = None
