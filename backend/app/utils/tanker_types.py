"""What a tanker is built to carry, and its size class.

``vessels.tanker_type`` holds the type and ``vessels.tanker_type_source`` says how we know it, best
first: the ship register, the ship's name, the hull of a large LNG carrier, the text type of the
hormuz.now feed, and last its size, which is only a probable crude carrier. NULL = unknown.

AIS ship types 81-84 are hazard categories, not cargo types, so they are never used here.
"""

from __future__ import annotations

from typing import Optional

from app.utils.cargo import classify_tanker_hull, sourced_dwt
from app.utils.gas_carriers import gas_carrier_kind

CRUDE, PRODUCT, CHEMICAL, LNG, LPG, SPECIAL = "crude", "product", "chemical", "lng", "lpg", "special"

SOURCE_REGISTRY = "registry"
SOURCE_NAME = "name"
SOURCE_HULL = "hull"
SOURCE_HORMUZ_NOW = "hormuz_now"
SOURCE_SIZE = "size"
# The feed's text type is right less often than these, so it never replaces them
SOURCES_ABOVE_FEED = (SOURCE_REGISTRY, SOURCE_NAME, SOURCE_HULL)

# (deadweight from, class), largest first
_SIZE_BY_DWT = (
    (200_000, "VLCC"), (120_000, "Suezmax"), (80_000, "Aframax"), (55_000, "Panamax"), (25_000, "MR"),
    (10_000, "Handy"), (0, "Small"),
)
_SIZE_BY_HULL_CLASS = {
    "ULCC": "VLCC", "VLCC": "VLCC", "Suezmax": "Suezmax", "Aframax": "Aframax", "LR1": "Panamax", "MR": "MR",
    "Handysize": "Handy", "Coastal": "Small",
}
_CRUDE_SIZES = ("VLCC", "Suezmax", "Aframax")
_LARGEST_OIL_SIZES = ("VLCC", "Suezmax")
_TANKER_WORDS = ("tank", "gas", "lng", "lpg", "oil", "asphalt")
_NOT_OIL_OR_GAS = ("water", "wine", "juice", "edible", "vegetable", "co2")


def size_class(
    dwt: Optional[float], dwt_source: Optional[str], length: Optional[float], beam: Optional[float]
) -> Optional[str]:
    """Size class by sourced deadweight, else by hull length; None when neither is known."""
    known_dwt = sourced_dwt(dwt, dwt_source)
    if known_dwt:
        return next(name for lowest, name in _SIZE_BY_DWT if known_dwt >= lowest)
    hull_class = classify_tanker_hull(length, beam)
    if hull_class:
        return _SIZE_BY_HULL_CLASS[hull_class]
    return "Small" if length else None


def type_from_text(ship_type: Optional[str]) -> Optional[str]:
    """Tanker type from a register's or feed's wording; None when it does not say ("Oil tanker")."""
    text = (ship_type or "").lower()
    if any(word in text for word in _NOT_OIL_OR_GAS):
        return None
    if "lpg" in text or "other than lng" in text:
        return LPG
    if "lng" in text:
        return LNG
    if "gas carrier" in text:
        return LPG  # EU MRV wording, which lists LNG carriers apart
    if any(word in text for word in ("bunker", "asphalt", "bitumen")):
        return SPECIAL
    if "crude" in text or "shuttle" in text:
        return CRUDE
    # Ships certified for both mostly carry oil products
    if "product" in text or "oil/chemical" in text:
        return PRODUCT
    return CHEMICAL if "chemical" in text else None


def is_other_ship_kind(register_type: str) -> bool:
    """The register calls this ship something else, such as a tug: a wrong IMO, or no tanker at all."""
    text = register_type.lower()
    return text not in ("", "not available") and not any(word in text for word in _TANKER_WORDS)


# Tugs are not in this list, as the largest push oil barges. Neither are "Cargo" and other words of AIS: the register
# has them for real tankers too, such as INDEPENDENCE (IMO 9710191)
_SURELY_OTHER_WORDS = (
    "container", "passenger", "ro-ro", "vehicle", "refrigerated", "reefer", "livestock", "fishing", "trawler", "yacht",
)
_CAN_CARRY_OIL_OR_GAS = ("combination carrier", "fsru")


def is_surely_no_tanker(register_type: str, *, is_type_verified: bool, is_same_mmsi: bool) -> bool:
    """Whether to hide a ship because of its register row. When in doubt it stays.

    A verified type counts for every kind of ship. Any other only for kinds that cannot be mistaken, and when the
    register knows the ship under the same MMSI.
    """
    text = register_type.lower()
    if not is_other_ship_kind(register_type) or any(word in text for word in _CAN_CARRY_OIL_OR_GAS):
        return False
    return is_type_verified or (is_same_mmsi and any(word in text for word in _SURELY_OTHER_WORDS))


def classify_tanker(
    *,
    register_type: Optional[str],
    feed_type: Optional[str],
    name: Optional[str],
    length: Optional[float],
    beam: Optional[float],
    max_draft: Optional[float],
    size: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """``(tanker_type, tanker_type_source)``; both None when nothing tells.

    ``register_type`` is the wording of a register row already checked to describe this ship,
    ``feed_type`` a type stored earlier from the hormuz.now feed.
    """
    registered = type_from_text(register_type)
    if registered in (PRODUCT, CHEMICAL) and size in _LARGEST_OIL_SIZES:
        registered = None  # No such ships exist: a crude carrier with the wrong wording
    if registered:
        return registered, SOURCE_REGISTRY
    if "oil" not in (register_type or "").lower():
        gas = gas_carrier_kind(name, length, beam, max_draft)
        if gas:
            return gas
    if feed_type:
        return feed_type, SOURCE_HORMUZ_NOW
    if size in _CRUDE_SIZES:
        return CRUDE, SOURCE_SIZE
    return None, None
