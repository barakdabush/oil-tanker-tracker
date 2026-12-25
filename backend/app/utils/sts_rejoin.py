"""Did two ships stay together between two recorded meetings?"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from datetime import datetime, timedelta

from app.config import settings
from app.utils.geo import haversine_km

_MAX_TIME_DIFF = timedelta(minutes=30)  # Positions are stored about every 30 minutes


def _pair_distances(track: Sequence, other: Sequence) -> list[tuple[datetime, float]]:
    """``(time, km)`` for every fix of ``track`` with a fix of ``other`` close to it in time."""
    times = [fix.time for fix in other]
    pairs = []
    for fix in track:
        at = bisect.bisect_left(times, fix.time)
        near = other[max(at - 1, 0) : at + 1]
        mate = min(near, key=lambda f: abs(f.time - fix.time), default=None)
        if mate and abs(mate.time - fix.time) <= _MAX_TIME_DIFF:
            pairs.append((fix.time, haversine_km(fix.latitude, fix.longitude, mate.latitude, mate.longitude)))
    return pairs


def stayed_together(track_a: Sequence, track_b: Sequence, start: datetime, end: datetime) -> bool:
    """True when nothing shows the ships apart from ``start`` to ``end``, and they were not unseen for too long."""
    if end <= start:
        return True
    if end - start > timedelta(hours=settings.STS_REJOIN_MAX_GAP_HOURS):
        return False
    pairs = [(time, km) for time, km in _pair_distances(track_a, track_b) if start <= time <= end]
    if any(km > settings.STS_REJOIN_MAX_APART_KM for _, km in pairs):
        return False
    seen = [start, *(time for time, _ in pairs), end]
    longest = max(after - before for before, after in zip(seen, seen[1:]))
    return longest <= timedelta(hours=settings.STS_REJOIN_MAX_SILENCE_HOURS)
