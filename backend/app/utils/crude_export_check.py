"""Compare the crude we saw loaded at US ports with the weekly exports the EIA reports.

EIA weeks run from Saturday to Friday. A week counts only when we were listening on all of its days: otherwise our
number would be low because of us, and not because of the method.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Mapping, Optional

from app.schemas.data_quality import CrudeExportCheck, CrudeExportPort, CrudeExportWeek

DAYS = 7
_LISTENING = ("ok", "partial")


@dataclass(frozen=True)
class CrudeCall:
    """A foreign tanker that left a US port, loaded or with an unknown change of cargo."""

    day: date
    port: str
    barrels: Optional[float]  # None: could not be measured
    surely_crude: bool  # False: large enough for crude, but of unknown type


def _kbd(calls: Iterable[CrudeCall], days: int) -> float:
    return sum(call.barrels or 0.0 for call in calls) / days / 1000


def _week(ending: date, official: float, calls: list[CrudeCall], listening: bool) -> CrudeExportWeek:
    if not listening:
        return CrudeExportWeek(week_ending=ending, official_kbd=official)
    crude = [call for call in calls if call.surely_crude]
    return CrudeExportWeek(
        week_ending=ending,
        official_kbd=official,
        ours_kbd=round(_kbd(crude, DAYS), 1),
        ours_possible_kbd=round(_kbd(calls, DAYS), 1),
        loadings=sum(1 for call in crude if call.barrels),
        unmeasured_calls=sum(1 for call in crude if not call.barrels),
    )


def compare(
    calls: Iterable[CrudeCall],
    official_kbd: Mapping[date, float],
    coverage: Mapping[date, str],
    listening_since: Optional[date],
    ports: Iterable[str],
) -> CrudeExportCheck:
    """``official_kbd``: by the Friday the week ends on. ``listening_since``: first day with calls at US ports."""
    calls, weeks, compared = list(calls), [], []
    for ending in sorted(official_kbd):
        days = [ending - timedelta(days=n) for n in range(DAYS)]
        listening = (
            listening_since is not None
            and days[-1] >= listening_since
            and all(coverage.get(day) in _LISTENING for day in days)
        )
        in_week = [call for call in calls if days[-1] <= call.day <= ending]
        weeks.append(_week(ending, official_kbd[ending], in_week, listening))
        if listening:
            compared += in_week

    counted = [week for week in weeks if week.ours_kbd is not None]
    official = sum(week.official_kbd for week in counted)
    return CrudeExportCheck(
        weeks=weeks,
        compared_weeks=len(counted),
        share_pct=round(100 * sum(w.ours_kbd for w in counted) / official, 1) if official else None,
        share_possible_pct=round(100 * sum(w.ours_possible_kbd for w in counted) / official, 1) if official else None,
        ports=[
            CrudeExportPort(
                name=port,
                ours_kbd=round(_kbd((c for c in compared if c.port == port and c.surely_crude), DAYS * len(counted)), 1),
            )
            for port in ports
        ] if counted else [],
    )
