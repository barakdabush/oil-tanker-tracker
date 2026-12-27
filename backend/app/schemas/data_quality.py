"""How complete our data is."""

from datetime import datetime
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
