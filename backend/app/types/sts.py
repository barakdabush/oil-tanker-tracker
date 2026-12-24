"""Types shared by the STS geometry, cargo assessment and detector."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class HullFix:
    """One tanker's position, heading and size at a moment."""

    lat: float
    lon: float
    heading: Optional[float] = None
    length: Optional[float] = None
    beam: Optional[float] = None


@dataclass(frozen=True)
class CargoAssessment:
    """Whether oil moved between two tankers during an encounter."""

    transfer: str  # confirmed | possible | unlikely | unknown
    from_mmsi: Optional[int] = None
    barrels: Optional[float] = None


@dataclass(frozen=True)
class ShipMeetings:
    """One tanker and the sizes (DWT, None when unknown) of the other tankers it met around that time."""

    mmsi: int
    name: str
    dwt: Optional[float]
    partner_dwts: tuple[Optional[float], ...] = ()


@dataclass(frozen=True)
class OilFlow:
    """The likely purpose and direction of an STS meeting, with the reasons in plain words."""

    kind: str  # cargo | possible_cargo | fuel_supply | storage | unknown
    from_mmsi: Optional[int] = None
    confidence: Optional[str] = None  # high | medium; None for possible_cargo and unknown
    reasons: tuple[str, ...] = ()
