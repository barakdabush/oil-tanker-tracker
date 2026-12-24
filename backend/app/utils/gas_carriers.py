"""Tell gas carriers from oil tankers. AIS gives both the same ship type (80-89).

Two clues proved reliable on the live fleet: the ship's name, and the long, narrow hull of
large LNG carriers. Medium LPG carriers share their size with some oil tankers, so without a
telling name they are not recognised.
"""

from __future__ import annotations

import re
from typing import Optional

_NAME = re.compile(r"\b(?:GAS(?:LOG|CHEM)?|GAZ|LPGC?|METHANE|ETHANE|ETHYLENE|PROPANE|BUTANE)\b|LNG|\b[A-Z]+GAS\b")
_NOT_GAS = re.compile(r"\b(?:BATANGAS|DEGAS|VARGAS|VEGAS)\b")
# (shortest, longest, narrowest, widest) in metres; Suezmax tankers of 280-287 m are wider than 46
_LNG_HULLS = ((280, 300, 41, 46), (288, 300, 41, 52), (313, 317, 49, 51), (343, 347, 53, 55))
_LNG_MAX_DRAFT_M = 13.0  # Gas is light, so even a full LNG carrier does not sit deeper


def gas_carrier_reason(
    name: Optional[str], length: Optional[float], beam: Optional[float], max_draft: Optional[float] = None
) -> Optional[str]:
    """Why this ship is taken for a gas carrier; None when nothing says so."""
    if _NAME.search(_NOT_GAS.sub("", (name or "").upper())):
        return "has a gas carrier's name"
    if not length or not beam or (max_draft or 0) > _LNG_MAX_DRAFT_M:
        return None
    long, wide = max(length, beam), min(length, beam)  # Some crews swap the two
    if any(low <= long <= high and narrow <= wide <= broad for low, high, narrow, broad in _LNG_HULLS):
        return f"has the hull of an LNG carrier ({long:.0f} x {wide:.0f} m)"
    return None
