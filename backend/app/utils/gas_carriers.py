"""Tell gas carriers from oil tankers. AIS gives both the same ship type (80-89).

Two clues proved reliable on the live fleet: the ship's name, and the long, narrow hull of
large LNG carriers. Medium LPG carriers share their size with some oil tankers, so without a
telling name they are not recognised.
"""

from __future__ import annotations

import re
from typing import Optional

_NAME = re.compile(r"\b(?:GAS(?:LOG|CHEM)?|GAZ|LPGC?|METHANE|ETHANE|ETHYLENE|PROPANE|BUTANE)\b|LNG|\b[A-Z]+GAS\b")
_LNG_NAME = re.compile(r"LNG|\bGASLOG\b|\bMETHANE\b")
_LNG_MIN_LENGTH_M = 240.0  # The longest LPG carriers are 230 m
_NOT_GAS = re.compile(r"\b(?:BATANGAS|DEGAS|VARGAS|VEGAS)\b")
# (shortest, longest, narrowest, widest) in metres; Suezmax tankers of 280-287 m are wider than 46
_LNG_HULLS = ((280, 300, 41, 46), (288, 300, 41, 52), (313, 317, 49, 51), (343, 347, 53, 55))
_LNG_MAX_DRAFT_M = 13.0  # Gas is light, so even a full LNG carrier does not sit deeper


def _has_gas_name(name: Optional[str]) -> bool:
    return _NAME.search(_NOT_GAS.sub("", (name or "").upper())) is not None


def _has_lng_hull(length: Optional[float], beam: Optional[float], max_draft: Optional[float]) -> bool:
    if not length or not beam or (max_draft or 0) > _LNG_MAX_DRAFT_M:
        return False
    long, wide = max(length, beam), min(length, beam)  # Some crews swap the two
    return any(low <= long <= high and narrow <= wide <= broad for low, high, narrow, broad in _LNG_HULLS)


def gas_carrier_reason(
    name: Optional[str], length: Optional[float], beam: Optional[float], max_draft: Optional[float] = None
) -> Optional[str]:
    """Why this ship is taken for a gas carrier; None when nothing says so."""
    if _has_gas_name(name):
        return "has a gas carrier's name"
    if _has_lng_hull(length, beam, max_draft):
        return f"has the hull of an LNG carrier ({max(length, beam):.0f} x {min(length, beam):.0f} m)"
    return None


def gas_carrier_kind(
    name: Optional[str], length: Optional[float], beam: Optional[float], max_draft: Optional[float] = None
) -> Optional[tuple[str, str]]:
    """``("lng" | "lpg", "name" | "hull")`` for a gas carrier; None when nothing says it is one."""
    if _has_gas_name(name):
        is_lng = _LNG_NAME.search((name or "").upper()) or max(length or 0, beam or 0) >= _LNG_MIN_LENGTH_M
        return ("lng" if is_lng else "lpg"), "name"
    if _has_lng_hull(length, beam, max_draft):
        return "lng", "hull"
    return None
