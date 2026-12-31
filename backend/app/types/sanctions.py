"""What is read from a sanctions list file."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass
class UkShip:
    uid: str
    name: str
    regime: str
    has_primary_name: bool = False
    imo: Optional[int] = None
    measures: list[str] = field(default_factory=list)
    designated_on: Optional[date] = None


@dataclass(frozen=True)
class UkSanctionsFile:
    list_date: date
    ships: list[UkShip]
