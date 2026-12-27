"""Pick the best deadweight for a ship from an open ship register row.

AIS does not send deadweight. A registered value beats everything; failing that, gross tonnage gives
a close estimate (median error 2-6% for tankers over 5,000 GT, live fleet of 2026-12-24), which
replaces our guess from length x beam but not a value a feed reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.utils.cargo import DWT_SOURCE_GROSS_TONNAGE, DWT_SOURCE_REGISTRY, contradicts_hull, fits_full_load
from app.utils.gas_carriers import gas_carrier_reason

# (gross tonnage below, tonnes of deadweight per GT): medians per size band
_OIL_DWT_PER_GT = (
    (5_000, 1.46), (20_000, 1.48), (35_000, 1.63), (50_000, 1.75), (70_000, 1.81), (100_000, 1.89),
    (float("inf"), 1.93),
)
_GAS_DWT_PER_GT = ((70_000, 1.12), (float("inf"), 0.80))
_PLAUSIBLE_DWT_PER_GT = (0.35, 2.3)
_SMALLEST_JUDGED_LENGTH_M = 60.0
_TANKER_TYPE_WORDS = ("tank", "gas", "lng", "lpg")
_GAS_TYPE_WORDS = ("gas", "lng", "lpg")


@dataclass(frozen=True)
class RegistryEntry:
    imo: int
    ship_type: str
    deadweight: Optional[float]
    gross_tonnage: Optional[float]
    deadweight_source: str = DWT_SOURCE_REGISTRY
    draught: Optional[float] = None
    is_type_verified: bool = False  # From the EU MRV reports, which a verifier checks
    mmsi: Optional[int] = None


@dataclass(frozen=True)
class RegistryMatch:
    """What the register says about one ship. ``dwt`` is None when it has nothing better."""

    dwt: Optional[float]
    dwt_source: Optional[str]
    is_gas_carrier: bool
    full_draft: Optional[float] = None  # registered maximum draught, checked against the deadweight
    ship_type: str = ""  # the register's wording, read by app.utils.tanker_types


def _has_word(ship_type: str, words: tuple[str, ...]) -> bool:
    return any(word in ship_type.lower() for word in words)


def _dwt_from_gross_tonnage(gross_tonnage: float, is_gas: bool) -> float:
    bands = _GAS_DWT_PER_GT if is_gas else _OIL_DWT_PER_GT
    return round(gross_tonnage * next(ratio for limit, ratio in bands if gross_tonnage < limit), -2)


def _fits_hull(dwt: float, length: Optional[float], beam: Optional[float]) -> bool:
    if 0 < max(length or 0.0, beam or 0.0) < _SMALLEST_JUDGED_LENGTH_M:
        return True  # Such a size is often an AIS error, and the IMO number says which ship it is
    return not contradicts_hull(dwt, length, beam)


def match_registry(
    entry: RegistryEntry,
    *,
    name: Optional[str],
    length: Optional[float],
    beam: Optional[float],
    dwt_source: Optional[str],
) -> Optional[RegistryMatch]:
    """Judge one register row for one of our ships; None when it describes a different ship."""
    is_gas = _has_word(entry.ship_type, _GAS_TYPE_WORDS) or gas_carrier_reason(name, length, beam) is not None
    registered, gross_tonnage = entry.deadweight, entry.gross_tonnage

    if registered:
        low, high = _PLAUSIBLE_DWT_PER_GT
        fits_tonnage = not gross_tonnage or low <= registered / gross_tonnage <= high
        if fits_tonnage and _fits_hull(registered, length, beam):
            # The register mixes maximum draughts with ones read from AIS on a day the ship was not full
            full = entry.draught if entry.draught and fits_full_load(entry.draught, registered, length, beam) else None
            return RegistryMatch(registered, entry.deadweight_source, is_gas, full, entry.ship_type)

    if entry.ship_type and not _has_word(entry.ship_type, _TANKER_TYPE_WORDS):
        return None
    if not gross_tonnage:
        # A row without any tonnage can only tell the type
        return None if registered else RegistryMatch(None, None, is_gas, ship_type=entry.ship_type)
    estimated = _dwt_from_gross_tonnage(gross_tonnage, is_gas)
    if contradicts_hull(estimated, length, beam):
        return None
    if dwt_source not in (None, DWT_SOURCE_GROSS_TONNAGE):
        return RegistryMatch(None, None, is_gas, ship_type=entry.ship_type)
    return RegistryMatch(estimated, DWT_SOURCE_GROSS_TONNAGE, is_gas, ship_type=entry.ship_type)
