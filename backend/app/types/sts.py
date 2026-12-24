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
    spot_partner_dwts: tuple[Optional[float], ...] = ()  # those met where this meeting took place
    days_at_spot: float = 0.0  # between the first and the last meeting there
    gas_reason: Optional[str] = None  # why it is taken for a gas carrier
    dwt_is_guess: bool = False  # guessed from length x beam


@dataclass(frozen=True)
class OilFlow:
    """The likely purpose and direction of an STS meeting, with the reasons in plain words."""

    kind: str  # gas | cargo | possible_cargo | small_visit | fuel_supply | storage | unknown
    from_mmsi: Optional[int] = None
    confidence: Optional[str] = None  # high | medium; None when the direction has no clues
    reasons: tuple[str, ...] = ()
