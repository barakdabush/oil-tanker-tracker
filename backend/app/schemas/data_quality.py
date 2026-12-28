"""How complete our data is."""

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel


class CargoCoverage(BaseModel):
    """Ships of one size. The three capacity counts add up to ``ships``, and so do the three cargo counts."""

    size_class: Optional[str] = None  # None: size unknown, or the total
    ships: int = 0
    capacity_sourced: int = 0  # deadweight from a register or a feed
    capacity_estimated: int = 0  # from gross tonnage or from ships of the same size
    capacity_unknown: int = 0
    cargo_estimated: int = 0  # cargo on board is always an estimate
    cargo_gas: int = 0  # gas carriers, which we do not weigh
    cargo_unknown: int = 0


class CargoCoverageResponse(BaseModel):
    checked_at: datetime
    window_days: int
    total: CargoCoverage
    sizes: list[CargoCoverage]


class CrudeExportWeek(BaseModel):
    """One week, Saturday to Friday. Barrels are thousands a day."""

    week_ending: date
    official_kbd: float  # EIA
    ours_kbd: Optional[float] = None  # loaded by crude tankers. None: we were not listening all week
    ours_possible_kbd: Optional[float] = None  # plus large tankers of unknown type
    loadings: int = 0
    unmeasured_calls: int = 0  # crude tankers whose draft before or after the call is unknown


class CrudeExportPort(BaseModel):
    name: str
    ours_kbd: float  # over the compared weeks


class CrudeExportCheck(BaseModel):
    weeks: list[CrudeExportWeek]  # oldest first
    compared_weeks: int
    share_pct: Optional[float] = None  # ours of the official figure, over the compared weeks
    share_possible_pct: Optional[float] = None
    ports: list[CrudeExportPort]
