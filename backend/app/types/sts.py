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
