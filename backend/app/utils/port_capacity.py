"""Berth capacity derived from each port's own history (no hand-typed constants).

Capacity is the 95th percentile of the average number of ships inside per day over the past 90 days
(app/services/port_usual.py), computed with the same counting definition as the live number, so live ÷ capacity
is a like-for-like ratio. Ports without enough history report no capacity rather
than a guess.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence

CAPACITY_WINDOW_DAYS = 90
CAPACITY_PERCENTILE = 0.95
MIN_HISTORY_DAYS = 7


def derive_berth_capacity(
    daily_berthed: Sequence[Optional[float]],
    *,
    min_days: int = MIN_HISTORY_DAYS,
) -> Optional[int]:
    """Nearest-rank percentile of the daily ships inside, or ``None`` with too little history."""
    vals = sorted(round(v) for v in daily_berthed if v is not None)
    if len(vals) < min_days:
        return None
    rank = max(1, math.ceil(CAPACITY_PERCENTILE * len(vals)))
    cap = vals[rank - 1]
    return cap if cap > 0 else None


def berth_utilization(live_berthed: Optional[int], capacity: Optional[int]) -> tuple[Optional[float], bool]:
    """Return ``(utilization_pct capped at 100, above_typical_peak)``.

    ``above_typical_peak`` is True when live traffic exceeds the port's usual busy-day
    level, which a percentage alone cannot express once capped.
    """
    if live_berthed is None or not capacity or capacity <= 0:
        return None, False
    raw = (live_berthed / float(capacity)) * 100.0
    return round(min(100.0, raw), 1), raw > 100.0
