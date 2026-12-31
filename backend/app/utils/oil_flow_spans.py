"""Barrels loaded per tanker per day, measured between a ship's own draft reports.

A candidate to replace the turnover in `oil_flow.py`, which reads too low: there an empty ship's ballast water counts
as oil on board, and a load is missed when the ship was silent for more than three days around it. Here:

- An empty ship has 0 barrels, as in the oil-on-water stock.
- Each pair of consecutive reports gives its days and its change of cargo together, so silence removes both or neither.
- Loads and discharges are averaged, as both measure the same oil.
- A ship heard for two months without any change has a crew that does not update the draft. It says nothing, so it is
  left out.
- A large crude ship cannot load and discharge within two days, so such a change and back is a typing error.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Optional

from app.utils.cargo import estimate_cargo_on_board, get_class_laden_ballast_thresholds
from app.utils.oil_flow import MIN_STEP_FILL, REVERSAL_MAX_DAYS, ShipSpec, capacity_of

MAX_GAP_DAYS = 30       # a longer silence can hide a whole voyage
STALE_AFTER_DAYS = 60   # no change of cargo for this long: the draft is not kept up to date


@dataclass
class ShipActivity:
    ship_days: float = 0.0
    barrel_days: float = 0.0
    barrels_moved: float = 0.0  # half of loads plus discharges
    changes: int = 0

    @property
    def is_stale(self) -> bool:
        return self.changes == 0 and self.ship_days >= STALE_AFTER_DAYS


def barrels_on_board(spec: ShipSpec, draft: float) -> Optional[float]:
    """0 at an empty ship's draft, the laden weight at a laden one, in between the way from empty to full."""
    limits = get_class_laden_ballast_thresholds(max(spec.length_m or 0.0, spec.beam_m or 0.0))
    if limits is None:
        return None
    ballast_max, laden_min = limits
    if draft <= ballast_max:
        return 0.0
    estimate = estimate_cargo_on_board(
        draft, own_empty_draft=spec.own_empty_draft, own_full_draft=spec.own_full_draft, length_m=spec.length_m,
        beam_m=spec.beam_m, dwt=spec.dwt, assume_laden=draft >= laden_min,
    )
    return estimate.barrels if estimate else None


def _without_typos(known: list[tuple[date, float]], least_change: float) -> list[tuple[date, float]]:
    """Leave out reports that differ from both neighbours, when those agree and are close in time."""
    kept = known[:1]
    for (day, barrels), (next_day, after) in zip(known[1:], known[2:]):
        before = kept[-1][1]
        is_typo = (
            (next_day - kept[-1][0]).days <= REVERSAL_MAX_DAYS
            and abs(after - before) < least_change <= abs(barrels - before)
        )
        if not is_typo:
            kept.append((day, barrels))
    return kept + known[1:][-1:]


def ship_activity(spec: ShipSpec, daily_drafts: Iterable[tuple[date, float]], max_gap_days: int = MAX_GAP_DAYS) -> ShipActivity:
    """``daily_drafts``: one valid draft per day, oldest first."""
    activity, capacity = ShipActivity(), capacity_of(spec)
    known = [(day, barrels) for day, draft in daily_drafts if (barrels := barrels_on_board(spec, draft)) is not None]
    if not capacity:
        return activity
    if spec.band == "crude":
        known = _without_typos(known, MIN_STEP_FILL * capacity)
    for (day, before), (next_day, after) in zip(known, known[1:]):
        days = (next_day - day).days
        if days > max_gap_days:
            continue
        activity.ship_days += days
        activity.barrel_days += days * (before + after) / 2
        if abs(after - before) >= MIN_STEP_FILL * capacity:
            activity.barrels_moved += abs(after - before) / 2
            activity.changes += 1
    return activity


def pooled(activities: Iterable[ShipActivity]) -> ShipActivity:
    """All ships that keep their draft up to date, together."""
    total = ShipActivity()
    for activity in activities:
        if not activity.is_stale:
            total.ship_days += activity.ship_days
            total.barrel_days += activity.barrel_days
            total.barrels_moved += activity.barrels_moved
            total.changes += activity.changes
    return total
