"""The type of an STS meeting. Every meeting gets exactly one; the first rule that fits wins.

1. storage: a ship of 100,000+ DWT that met 5+ different small tankers.
2. fuel_supply: exactly one of the two is a fuel barge, and no draft change says it received.
3. cargo: draft changed by 1 m or more, in opposite directions, or on one ship when both are
   larger than a small tanker.
4. possible_cargo: both are larger than a small tanker, but no draft changed.
5. unknown: everything else, including clues that disagree.

A small tanker is 12,000 DWT or less. A fuel barge is a small tanker that met 3+ different
tankers at least 1.5 times its size, or has "bunker" in its name. Meetings count when they
are within 90 days of this one. The limits live in ``app.config`` (``STS_*``); the words
shown to users are in ``frontend/src/components/sts/stsTypes.ts``.

Draft is typed in by crews and often never updated, so an unchanged draft is ignored. The
AIS destination is not used: it describes the current voyage, not the one of the meeting.
"""

from __future__ import annotations

import re
from typing import Optional

from app.config import settings
from app.types.sts import CargoAssessment, OilFlow, ShipMeetings

_SMALL = settings.STS_SUPPLY_CRAFT_MAX_DWT
_DAYS = settings.STS_ROLE_WINDOW_DAYS
_CLEARLY_LARGER = 1.5  # Similar-sized small tankers meet to swap cargo, not to refuel
_BUNKER_NAME_RE = re.compile(r"BUNKER", re.IGNORECASE)
_DISAGREE = "These clues disagree, so the direction is unclear"
_NO_DRAFT = "No usable draft change, which proves nothing either way"


def _tonnes(dwt: float) -> str:
    return f"{dwt / 1000:.0f}k DWT"


def _is_small(ship: ShipMeetings) -> bool:
    return ship.dwt is not None and ship.dwt <= _SMALL


def _is_large(ship: ShipMeetings) -> bool:
    return ship.dwt is not None and ship.dwt > _SMALL


def larger_partners(ship: ShipMeetings) -> int:
    return sum(1 for dwt in ship.partner_dwts if dwt and ship.dwt and dwt >= ship.dwt * _CLEARLY_LARGER)


def _small_partners(ship: ShipMeetings) -> int:
    return sum(1 for dwt in ship.partner_dwts if dwt and dwt <= _SMALL)


def _barge_reasons(ship: ShipMeetings) -> list[str]:
    """Why ``ship`` is a fuel barge; empty when it is not one."""
    met = larger_partners(ship)
    named = _BUNKER_NAME_RE.search(ship.name) is not None
    enough = met >= settings.STS_SUPPLIER_MIN_PARTNERS
    if not _is_small(ship) or not (enough or named):
        return []
    reasons = [f"{ship.name} is small ({_tonnes(ship.dwt)})"]
    if enough:
        reasons.append(f"{ship.name} met {met} larger ships within {_DAYS} days, like a fuel barge")
    if named:
        reasons.append(f'{ship.name} has "bunker" (ship fuel) in its name')
    return reasons


def _is_storage(ship: ShipMeetings) -> bool:
    return (
        ship.dwt is not None
        and ship.dwt >= settings.STS_STORAGE_MIN_DWT
        and _small_partners(ship) >= settings.STS_STORAGE_MIN_PARTNERS
    )


def _draft_reason(giver: str, cargo: CargoAssessment) -> str:
    if cargo.transfer == "confirmed":
        return f"Drafts moved in opposite directions: {giver} got lighter and the other ship heavier"
    return f"Only one ship's draft changed, which suggests {giver} gave oil"


def _storage(ship: ShipMeetings, other: ShipMeetings, cargo: CargoAssessment, draft: str) -> OilFlow:
    reason = f"{ship.name} ({_tonnes(ship.dwt)}) met {_small_partners(ship)} small tankers within {_DAYS} days, like floating storage"
    if cargo.from_mmsi == other.mmsi and _is_small(other):
        return OilFlow("storage", None, "medium", (reason, draft, _DISAGREE))
    if cargo.from_mmsi:
        return OilFlow("storage", cargo.from_mmsi, "high" if cargo.transfer == "confirmed" else "medium", (reason, draft))
    if _is_small(other):
        return OilFlow("storage", ship.mmsi, "medium", (reason, f"{other.name} is small and probably collected oil", draft))
    return OilFlow("storage", None, "medium", (reason, f"{other.name} may be filling or emptying it", draft))


def _fuel_supply(barge: ShipMeetings, other: ShipMeetings, cargo: CargoAssessment, draft: str) -> OilFlow:
    reasons = (*_barge_reasons(barge), draft)
    if cargo.from_mmsi == other.mmsi:
        return OilFlow("unknown", reasons=(*reasons, _DISAGREE))
    much_larger = other.dwt is not None and other.dwt >= barge.dwt * _CLEARLY_LARGER
    sure = much_larger and larger_partners(barge) >= settings.STS_SUPPLIER_SURE_PARTNERS
    return OilFlow("fuel_supply", barge.mmsi, "high" if sure or cargo.from_mmsi else "medium", reasons)


def _by_size(ship_a: ShipMeetings, ship_b: ShipMeetings, cargo: CargoAssessment, draft: str) -> OilFlow:
    """Neither ship has a known role, so only draft and size are left."""
    both_large = _is_large(ship_a) and _is_large(ship_b)
    if cargo.from_mmsi and (cargo.transfer == "confirmed" or both_large):
        return OilFlow("cargo", cargo.from_mmsi, "high" if cargo.transfer == "confirmed" else "medium", (draft,))
    if both_large:
        return OilFlow("possible_cargo", reasons=(f"Both ships are too large to be fuel barges (over {_tonnes(_SMALL)})", draft))
    sizes = tuple(
        f"{ship.name} is small ({_tonnes(ship.dwt)}), but does not behave like a fuel barge" if _is_small(ship)
        else f"The size of {ship.name} is unknown"
        for ship in (ship_a, ship_b)
        if not _is_large(ship)
    )
    return OilFlow("unknown", reasons=(*sizes, draft))


def assess_flow(ship_a: ShipMeetings, ship_b: ShipMeetings, cargo: CargoAssessment) -> OilFlow:
    """Apply the rules in the module docstring, in order."""
    names = {ship_a.mmsi: ship_a.name, ship_b.mmsi: ship_b.name}
    giver: Optional[str] = names.get(cargo.from_mmsi)
    draft = _draft_reason(giver, cargo) if giver else _NO_DRAFT
    pairs = ((ship_a, ship_b), (ship_b, ship_a))
    for ship, other in pairs:
        if _is_storage(ship):
            return _storage(ship, other, cargo, draft)
    barges = [(ship, other) for ship, other in pairs if _barge_reasons(ship)]
    if len(barges) == 2:
        return OilFlow("unknown", reasons=("Both ships are fuel barges", draft))
    if barges:
        return _fuel_supply(*barges[0], cargo, draft)
    return _by_size(ship_a, ship_b, cargo, draft)
