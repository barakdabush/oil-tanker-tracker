"""Daily barrels loaded and discharged at a port, from in-house draft-change events.

A day with no events is only a real zero if we could see the port that day, so each
day also carries the tracker's coverage status (ok | partial | blind | unknown).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Optional


@dataclass(frozen=True)
class PortCargoEventRow:
    day: date
    event_type: str  # loading | unloading | unknown
    barrels: Optional[float]


def build_daily_port_volumes(
    events: Iterable[PortCargoEventRow],
    start: date,
    end: date,
    coverage_by_day: dict[date, str],
) -> list[dict]:
    """One row per UTC day from `start` to `end` inclusive, zero-filled."""
    days: dict[date, dict] = {}
    cursor = start
    while cursor <= end:
        days[cursor] = {
            "date": cursor.isoformat(),
            "loaded_bbl": 0.0,
            "discharged_bbl": 0.0,
            "loading_events": 0,
            "discharge_events": 0,
            "coverage": coverage_by_day.get(cursor, "unknown"),
        }
        cursor += timedelta(days=1)

    for ev in events:
        row = days.get(ev.day)
        if row is None:
            continue
        barrels = float(ev.barrels or 0.0)
        if ev.event_type == "loading":
            row["loaded_bbl"] += barrels
            row["loading_events"] += 1
        elif ev.event_type == "unloading":
            row["discharged_bbl"] += barrels
            row["discharge_events"] += 1

    for row in days.values():
        row["net_bbl"] = row["loaded_bbl"] - row["discharged_bbl"]
    return list(days.values())


def summarize_port_volumes(series: list[dict]) -> dict:
    """Totals and which way the port mostly moves oil (export | import | mixed | idle)."""
    loaded = sum(r["loaded_bbl"] for r in series)
    discharged = sum(r["discharged_bbl"] for r in series)
    total = loaded + discharged
    if total <= 0:
        role = "idle"
    elif loaded >= 0.7 * total:
        role = "export"
    elif discharged >= 0.7 * total:
        role = "import"
    else:
        role = "mixed"
    return {
        "loaded_bbl": loaded,
        "discharged_bbl": discharged,
        "loading_events": sum(r["loading_events"] for r in series),
        "discharge_events": sum(r["discharge_events"] for r in series),
        "role": role,
        "blind_days": sum(1 for r in series if r["coverage"] == "blind"),
    }
