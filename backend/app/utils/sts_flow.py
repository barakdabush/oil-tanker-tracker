"""Work out what an STS meeting was for from what each ship usually does.

Draft is typed in by crews and often never updated, so an unchanged draft is ignored. What
a ship does for a living shows in whom it meets: a fuel barge visits many larger ships, and
floating storage is visited by many small ones.
"""

from __future__ import annotations

from typing import Optional

from app.config import settings
from app.types.sts import CargoAssessment, OilFlow, ShipMeetings
from app.utils.ais_destination import mentions_bunkering

_SMALL = settings.STS_SUPPLY_CRAFT_MAX_DWT
_CLEARLY_LARGER = 1.5  # Similar-sized small tankers meet to swap cargo, not to refuel


def _tonnes(dwt: float) -> str:
    return f"{dwt / 1000:.0f}k DWT"


def larger_partners(ship: ShipMeetings) -> int:
    return sum(1 for dwt in ship.partner_dwts if dwt and ship.dwt and dwt >= ship.dwt * _CLEARLY_LARGER)


def _small_partners(ship: ShipMeetings) -> int:
    return sum(1 for dwt in ship.partner_dwts if dwt and dwt <= _SMALL)


def _supplier(ship: ShipMeetings) -> Optional[tuple[str, list[str]]]:
    """Confidence and reasons when ``ship`` looks like a fuel supplier, else None."""
    if not ship.dwt or ship.dwt > _SMALL:
        return None
    met = larger_partners(ship)
    says_fuel = mentions_bunkering(ship.name, ship.destination)
    if met < settings.STS_SUPPLIER_MIN_PARTNERS and not says_fuel:
        return None
    reasons = [f"{ship.name} is small ({_tonnes(ship.dwt)})"]
    if met >= settings.STS_SUPPLIER_MIN_PARTNERS:
        reasons.append(f"{ship.name} met {met} larger ships in {settings.STS_ROLE_WINDOW_DAYS} days, like a fuel barge")
    if says_fuel:
        reasons.append(f"{ship.name} mentions bunkering (ship fuel) in its name or destination")
    return "high" if met >= settings.STS_SUPPLIER_SURE_PARTNERS else "medium", reasons


def _is_storage(ship: ShipMeetings) -> bool:
    return (
        ship.dwt is not None
        and ship.dwt >= settings.STS_STORAGE_MIN_DWT
        and _small_partners(ship) >= settings.STS_STORAGE_MIN_PARTNERS
    )


def _from_storage(storage: ShipMeetings, other: ShipMeetings) -> OilFlow:
    reason = f"{storage.name} ({_tonnes(storage.dwt)}) was visited by {_small_partners(storage)} small tankers, like floating storage"
    if not other.dwt or other.dwt > _SMALL:
        return OilFlow("storage", None, "medium", (reason, f"{other.name} may be filling or emptying it"))
    return OilFlow("storage", storage.mmsi, "medium", (reason, f"{other.name} is small and probably collected fuel"))


def _from_behaviour(ship_a: ShipMeetings, ship_b: ShipMeetings) -> OilFlow:
    for storage, other in ((ship_a, ship_b), (ship_b, ship_a)):
        if _is_storage(storage):
            return _from_storage(storage, other)
    suppliers = [(ship, found) for ship in (ship_a, ship_b) if (found := _supplier(ship))]
    if len(suppliers) == 2:
        reasons = [reason for _, (_, found) in suppliers for reason in found]
        return OilFlow("fuel_supply", None, "medium", (*reasons, "Both look like suppliers, so the direction is unclear"))
    if suppliers:
        [(ship, (confidence, reasons))] = suppliers
        partner = ship_b if ship is ship_a else ship_a
        if not partner.dwt or partner.dwt < ship.dwt * _CLEARLY_LARGER:
            confidence = "medium"  # Two small tankers may also be sharing cargo
        return OilFlow("fuel_supply", ship.mmsi, confidence, tuple(reasons))
    return OilFlow("unknown", reasons=("Neither ship behaves like a fuel supplier or floating storage",))


def assess_flow(ship_a: ShipMeetings, ship_b: ShipMeetings, cargo: CargoAssessment) -> OilFlow:
    """Combine behaviour with draft evidence; draft counts only when it changed."""
    behaviour = _from_behaviour(ship_a, ship_b)
    names = {ship_a.mmsi: ship_a.name, ship_b.mmsi: ship_b.name}
    if cargo.from_mmsi not in names:
        note = "No usable draft change, which proves nothing either way"
        return OilFlow(behaviour.kind, behaviour.from_mmsi, behaviour.confidence, (*behaviour.reasons, note))

    both_changed = cargo.transfer == "confirmed"
    giver = names[cargo.from_mmsi]
    draft_reason = (
        f"Drafts moved in opposite directions: {giver} got lighter and the other ship heavier"
        if both_changed
        else f"Only one ship's draft changed, which suggests {giver} gave oil"
    )
    if behaviour.kind == "unknown":
        return OilFlow("cargo", cargo.from_mmsi, "high" if both_changed else "medium", (draft_reason,))
    if behaviour.from_mmsi not in (None, cargo.from_mmsi):
        return OilFlow(
            behaviour.kind, None, "medium",
            (*behaviour.reasons, draft_reason, "These clues disagree, so the direction is unclear"),
        )
    confidence = "high" if both_changed else behaviour.confidence
    return OilFlow(behaviour.kind, cargo.from_mmsi, confidence, (*behaviour.reasons, draft_reason))
