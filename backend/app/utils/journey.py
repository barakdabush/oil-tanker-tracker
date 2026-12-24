"""Split a tanker's track into stops and sailing legs, and test stored tracks for STS meetings.

Pure functions over position fixes (objects with ``time``, ``latitude``, ``longitude``,
``speed``, ``heading`` and ``draft``), so they can be run on any recorded track.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Optional

from app.config import settings
from app.types.sts import HullFix
from app.utils.cargo import get_class_laden_ballast_thresholds, recorded_draft_m
from app.utils.geo import haversine_km
from app.utils.sts_geometry import distance_m, is_alongside, max_alongside_distance_m

_KM_PER_NM = 1.852
_STOP_RADIUS_KM = 3.0
_STOP_MIN_HOURS = 3.0
_MERGE_RADIUS_KM = 12.0  # Shifting within one anchorage is still one stop
_MERGE_GAP_HOURS = 18.0
_MIN_LEG_KM = 15.0
_PAIR_MAX_TIME_DIFF_S = 900  # Positions are stored about every 30 minutes
_MEETING_MIN_HOURS = 3.0
_MEETING_MIN_FIXES = 4
_MEETING_MIN_SHARE = 0.6
_STATIONARY_KNOTS = 1.0
PAIR_SEARCH = timedelta(hours=72)  # The live detector often records only part of a long meeting
_DRAFT_EDGE = timedelta(hours=1)


def _km(a, b) -> float:
    return haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)


def _hours(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600.0


def find_stops(track: Sequence) -> list[tuple[int, int]]:
    """Index ranges ``(first, last)`` where the ship stayed put, oldest first."""
    stops: list[tuple[int, int]] = []
    i = 0
    while i < len(track):
        j = i
        while j + 1 < len(track) and _km(track[i], track[j + 1]) < _STOP_RADIUS_KM:
            j += 1
        if _hours(track[i].time, track[j].time) >= _STOP_MIN_HOURS:
            stops.append((i, j))
            i = j + 1
        else:
            i += 1

    merged: list[tuple[int, int]] = []
    for first, last in stops:
        if merged:
            prev_first, prev_last = merged[-1]
            if (
                _km(track[prev_first], track[first]) < _MERGE_RADIUS_KM
                and _hours(track[prev_last].time, track[first].time) < _MERGE_GAP_HOURS
            ):
                merged[-1] = (prev_first, last)
                continue
        merged.append((first, last))
    return merged


def sailing_leg(fixes: Sequence) -> Optional[dict]:
    """Summary of the movement across ``fixes``; None when the ship barely moved."""
    pairs = list(zip(fixes, fixes[1:]))
    km = sum(_km(a, b) for a, b in pairs)
    if km <= _MIN_LEG_KM:
        return None
    return {
        "kind": "sail",
        "start_time": fixes[0].time,
        "end_time": fixes[-1].time,
        "distance_nm": round(km / _KM_PER_NM, 1),
        "silent_hours": round(max(_hours(a.time, b.time) for a, b in pairs), 1),
    }


def valid_drafts(fixes: Sequence, length: Optional[float]) -> list[float]:
    drafts = (recorded_draft_m(f.draft, f.time, length) for f in fixes)
    return [draft for draft in drafts if draft is not None]


def load_state(draft: Optional[float], length: Optional[float]) -> str:
    """``loaded``, ``empty`` or ``unknown`` for a draft on a hull of this length."""
    thresholds = get_class_laden_ballast_thresholds(length)
    if draft is None or thresholds is None:
        return "unknown"
    ballast_max, laden_min = thresholds
    if draft >= laden_min:
        return "loaded"
    return "empty" if draft <= ballast_max else "unknown"


def meeting_window(track: Sequence, other: Sequence, vessel, partner) -> Optional[tuple[datetime, datetime]]:
    """When two stored tracks lay alongside each other for hours, or None.

    Stored headings lag while a pair swings, so only a few fixes must match the strict
    rule; in between, staying within touching distance is enough (as in the detector).
    """
    times = [f.time for f in other]
    matched: list[datetime] = []
    close: list[tuple[datetime, bool]] = []
    for fix in track:
        if fix.speed is None or fix.speed >= _STATIONARY_KNOTS:
            continue
        at = bisect.bisect_left(times, fix.time)
        near = other[max(at - 1, 0) : at + 1]
        if not near:
            continue
        mate = min(near, key=lambda f: abs((f.time - fix.time).total_seconds()))
        if abs((mate.time - fix.time).total_seconds()) > _PAIR_MAX_TIME_DIFF_S:
            continue
        if mate.speed is None or mate.speed >= _STATIONARY_KNOTS:
            continue
        a = HullFix(fix.latitude, fix.longitude, fix.heading, vessel.length, vessel.beam)
        b = HullFix(mate.latitude, mate.longitude, mate.heading, partner.length, partner.beam)
        distance = distance_m(a, b)
        close.append((fix.time, distance <= max_alongside_distance_m(a, b)))
        if is_alongside(a, b) or distance <= settings.STS_PROXIMITY_M:
            matched.append(fix.time)
    if len(matched) < _MEETING_MIN_FIXES or _hours(matched[0], matched[-1]) < _MEETING_MIN_HOURS:
        return None
    during = [near for time, near in close if matched[0] <= time <= matched[-1]]
    if sum(during) < _MEETING_MIN_SHARE * len(during):
        return None
    return matched[0], matched[-1]


def between(track: Sequence, start: datetime, end: datetime) -> list:
    return [fix for fix in track if start <= fix.time <= end]


def full_meeting(start: datetime, end: datetime, tracks: Sequence, vessels: Sequence) -> tuple[datetime, datetime]:
    """The recorded meeting, widened to the whole time the stored tracks lay side by side."""
    nearby = [between(track, start - PAIR_SEARCH, end + PAIR_SEARCH) for track in tracks]
    window = meeting_window(*nearby, *vessels)
    if window is None or window[1] < start or window[0] > end:
        return start, end
    return min(start, window[0]), max(end, window[1])


def _until_next_stop(fixes: Sequence) -> Sequence:
    """``fixes`` up to the first stop away from where they begin; oil may be handled there too."""
    for first, _ in find_stops(fixes):
        if _km(fixes[0], fixes[first]) > _MERGE_RADIUS_KM:
            return fixes[:first]
    return fixes


def drafts_around(
    track: Sequence, length: Optional[float], start: datetime, end: datetime
) -> tuple[Optional[float], Optional[float]]:
    """Last draft reported before a meeting, and the newest one after it but before the next stop."""
    lead = timedelta(hours=settings.STS_DRAFT_LOOKBACK_HOURS)
    lag = timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    before = valid_drafts(between(track, start - lead, start + _DRAFT_EDGE), length)
    after = valid_drafts(_until_next_stop(between(track, end - _DRAFT_EDGE, end + lag)), length)
    return (before[-1] if before else None, after[-1] if after else None)


def meeting_verdict(cargo_transfer: str, swing_deg: Optional[float]) -> str:
    """Combine draft evidence with swing: a ship that cannot swing is at a jetty."""
    if swing_deg is not None and swing_deg <= settings.STS_JETTY_MAX_SWING_DEG:
        return "moored"
    if cargo_transfer == "confirmed" and swing_deg is not None and swing_deg > settings.STS_MIN_SWING_DEG:
        return "transfer"
    return "supply" if cargo_transfer == "unlikely" else "possible"
