"""Which drafts a ship really sailed at, told apart from typing errors.

Crews type the draft by hand. On 240 live ships (26 Sep - 25 Dec 2026), 80% of the jumps of 1 m or
more that lasted under 3 hours went straight back without a port call; of those that lasted
12-24 hours, 6% did.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Sequence

MIN_HOURS = 12.0
MIN_REPORTS = 3
# A register's maximum draught is dropped when the ship sat this much deeper for long enough
_DEEPER_THAN_REGISTERED = 1.03
# The deepest draft seen counts as "full" from this share of the typical full draft. Checked on 112 ships
# with a registered draught: below it, the typical value is closer to the registered one.
_FULL_FROM_SHARE = 0.95


@dataclass(frozen=True)
class DraftSighting:
    """A draft reported ``reports`` times between two moments."""

    draft: float
    first_seen: datetime
    last_seen: datetime
    reports: int


def _support(sightings: Iterable[DraftSighting]) -> dict[float, tuple[float, int]]:
    """``{draft: (hours held, reports)}``. A silence counts when the draft was the same on both sides."""
    held: dict[float, tuple[float, int]] = {}
    previous: Optional[DraftSighting] = None
    for sighting in sorted(sightings, key=lambda s: (s.first_seen, s.last_seen)):
        since = sighting.first_seen
        if previous and previous.draft == sighting.draft:
            since = min(since, previous.last_seen)
        hours, reports = held.get(sighting.draft, (0.0, 0))
        hours += (sighting.last_seen - since).total_seconds() / 3600.0
        held[sighting.draft] = (hours, reports + sighting.reports)
        previous = sighting
    return held


def _first_supported(held: dict[float, tuple[float, int]], drafts: Sequence[float]) -> Optional[float]:
    hours, reports = 0.0, 0
    for draft in drafts:
        hours += held[draft][0]
        reports += held[draft][1]
        if hours >= MIN_HOURS and reports >= MIN_REPORTS:
            return draft
    return None


def trusted_extremes(sightings: Iterable[DraftSighting]) -> tuple[Optional[float], Optional[float]]:
    """The lightest and deepest draft of a ship, each held or passed for MIN_HOURS in MIN_REPORTS reports."""
    held = _support(sightings)
    lightest_first = sorted(held)
    return _first_supported(held, lightest_first), _first_supported(held, lightest_first[::-1])


def full_draft(own: Optional[float], registered: Optional[float], typical: Optional[float]) -> Optional[float]:
    """The ship's own full draft: the registered maximum, or the deepest one seen if that is about as
    deep as ships of its length get. None when the ship was never seen full."""
    if registered is not None and (own is None or own <= registered * _DEEPER_THAN_REGISTERED):
        return registered
    if own is not None and typical is not None and own < typical * _FULL_FROM_SHARE:
        return None
    return own
