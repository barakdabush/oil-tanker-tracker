"""One physical ship, whatever names and MMSIs it has used."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple, Optional

if TYPE_CHECKING:
    from app.models import Vessel


class ShipId(NamedTuple):
    mmsi: int
    imo: Optional[int]


@dataclass(frozen=True)
class OtherIdentity:
    """A name or MMSI the ship used besides the one shown."""

    mmsi: int
    name: Optional[str]
    flag: Optional[str]
    first_seen: datetime
    last_seen: datetime
    newer: bool  # it was used after the shown one
    source: str  # ais: heard by us, gfw: known only from Global Fishing Watch
    probable: bool = False  # joined by IMO after a silence too long to check the move


@dataclass(frozen=True)
class Hull:
    ids: tuple[ShipId, ...]  # the ship asked for, then its other MMSIs
    current: Vessel  # the record heard last
    others: tuple[OtherIdentity, ...] = ()  # newest first
    probable: frozenset[int] = frozenset()  # MMSIs whose move was too long ago to check

    @property
    def mmsis(self) -> tuple[int, ...]:
        return tuple(ship.mmsi for ship in self.ids)

    @property
    def imo(self) -> Optional[int]:
        return self.ids[0].imo
