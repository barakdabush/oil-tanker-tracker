"""Borrow a deadweight from ships of the same build.

Ships of one design share length, beam and deadweight. For a ship no source knows, the median of the
register's oil tankers with the same size is much closer than a formula (docs/cargo-weight.md).
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Optional

from app.utils.cargo import contradicts_hull

_SIZE_TOLERANCE_M = 1  # AIS and registers round a hull differently
_MIN_SISTERS = 3
_SMALLEST_LENGTH_M = 60
_OIL_TANKER_WORDS = ("tank", "crude", "oil")
_GAS_WORDS = ("gas", "lng", "lpg")


def _size_key(length: float, beam: float) -> tuple[int, int]:
    return round(max(length, beam)), round(min(length, beam))  # Some crews swap the two


class SisterShips:
    """Registered oil tankers by hull size."""

    def __init__(self) -> None:
        self._by_size: dict[tuple[int, int], dict[str, float]] = defaultdict(dict)

    def add(self, imo: str, ship_type: str, length: Optional[float], beam: Optional[float], dwt: Optional[float]) -> None:
        kind = ship_type.lower()
        if not (length and beam and dwt) or contradicts_hull(dwt, length, beam):
            return
        if any(word in kind for word in _GAS_WORDS) or not any(word in kind for word in _OIL_TANKER_WORDS):
            return
        self._by_size[_size_key(length, beam)][imo] = dwt

    def deadweight(self, length: Optional[float], beam: Optional[float]) -> Optional[float]:
        """Median deadweight of at least three ships this size, or None."""
        if not length or not beam or max(length, beam) < _SMALLEST_LENGTH_M:
            return None
        long, wide = _size_key(length, beam)
        offsets = range(-_SIZE_TOLERANCE_M, _SIZE_TOLERANCE_M + 1)
        sisters = [
            dwt for dl in offsets for dw in offsets for dwt in self._by_size.get((long + dl, wide + dw), {}).values()
        ]
        if len(sisters) < _MIN_SISTERS:
            return None
        median = round(statistics.median(sisters), -2)
        return None if contradicts_hull(median, length, beam) else median
