"""AIS receiver-coverage confidence per map cell.

"No ships here" is only meaningful if we could have seen them. Each grid cell is
scored from how many distinct feeds and vessels reported there recently, compared
with how active the cell was over the past week.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

LEVELS = ("high", "medium", "low", "gone_quiet", "no_data")

FRESH_MINUTES = 60.0
STALE_MINUTES = 180.0
ACTIVE_WEEK_MIN_VESSELS = 3  # cell counts as "normally busy" with >= this many vessels in 7d


@dataclass
class CellStats:
    vessels_now: int
    sources_now: int
    newest_age_min: Optional[float]
    vessels_7d: int


def score_cell(c: CellStats) -> str:
    """Classify a cell.

    * ``no_data``: never really seen traffic and nothing now (may just be open sea)
    * ``gone_quiet``: normally busy but silent now (possible blind spot or AIS-off)
    * ``low``: reporting, but a single feed with few vessels or only stale positions
    * ``medium``: reporting from one feed with a healthy vessel count or from two feeds with few vessels
    * ``high``: two or more feeds, enough vessels, fresh positions
    """
    if c.vessels_now <= 0:
        return "gone_quiet" if c.vessels_7d >= ACTIVE_WEEK_MIN_VESSELS else "no_data"
    age = c.newest_age_min if c.newest_age_min is not None else float("inf")
    if age > STALE_MINUTES:
        return "low"
    if c.sources_now >= 2 and c.vessels_now >= 5 and age <= FRESH_MINUTES:
        return "high"
    if c.sources_now >= 2 or (c.vessels_now >= 5 and age <= FRESH_MINUTES):
        return "medium"
    return "low"


def transit_crosscheck(
    live_in_polygon: int,
    portwatch_7d_avg_total: Optional[float],
    gone_quiet_cells: int,
    active_cells: int,
) -> dict:
    """Compare our live strait count to the PortWatch 7-day daily average.

    Live count is a snapshot and PortWatch is a daily transit total, so they are not
    equal quantities; this only flags the case where both are far below baseline
    *and* our own coverage has holes, i.e. a low count cannot be trusted.
    """
    blind_share = (gone_quiet_cells / active_cells) if active_cells else 0.0
    if portwatch_7d_avg_total is None:
        status = "no_reference"
    elif live_in_polygon <= 5 and portwatch_7d_avg_total <= 10:
        status = "both_low_unverified" if blind_share >= 0.15 else "both_low_consistent"
    else:
        status = "consistent"
    return {
        "status": status,
        "live_in_polygon": live_in_polygon,
        "portwatch_7d_avg_total": portwatch_7d_avg_total,
        "blind_share_of_active_cells": round(blind_share, 3),
        "note": {
            "both_low_unverified": "Traffic looks very low, but a large share of normally busy cells went quiet. Treat as possible coverage loss, not confirmed disruption.",
            "both_low_consistent": "Traffic looks very low and our coverage of normally busy areas is intact.",
            "consistent": "Live count is not out of line with the reference.",
            "no_reference": "No PortWatch reference available.",
        }[status],
    }
