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
    call_days: Iterable[date] = (),
    tracked_since: Optional[date] = None,
    port_tracking_known: bool = False,
) -> list[dict]:
    """One row per UTC day from `start` to `end` inclusive, zero-filled.

    `call_days` holds the departure day of every port call we saw (from `port_calls`,
    whether or not its draft showed a cargo change). `calls_seen` is at least the day's
    event count, so events from before port calls were recorded still count as calls.

    With `port_tracking_known`, `tracked_since` is the first day in the window on which any
    tanker was recorded at this port (None: none at all). Days before it are `blind` for
    this port even when the global feed was fine: the port was outside our AIS areas or no
    receiver hears it, so a zero there means "not seen", not "nothing moved".
    """
    days: dict[date, dict] = {}
    cursor = start
    while cursor <= end:
        days[cursor] = {
            "date": cursor.isoformat(),
            "loaded_bbl": 0.0,
            "discharged_bbl": 0.0,
            "loading_events": 0,
            "discharge_events": 0,
            "calls_seen": 0,
            "coverage": coverage_by_day.get(cursor, "unknown"),
        }
        if port_tracking_known and (tracked_since is None or cursor < tracked_since):
            days[cursor]["coverage"] = "blind"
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

    for day in call_days:
        if day in days:
            days[day]["calls_seen"] += 1

    for row in days.values():
        row["net_bbl"] = row["loaded_bbl"] - row["discharged_bbl"]
        row["calls_seen"] = max(row["calls_seen"], row["loading_events"] + row["discharge_events"])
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
        "calls_seen": sum(r["calls_seen"] for r in series),
        "role": role,
        "blind_days": sum(1 for r in series if r["coverage"] == "blind"),
    }


@dataclass(frozen=True)
class ExternalPortDay:
    """One day of an external benchmark (IMF PortWatch) for the same port."""

    tanker_calls: int
    import_tonnes: float
    export_tonnes: float


def attach_external_volumes(
    series: list[dict],
    external_by_day: dict[date, ExternalPortDay],
    barrels_per_tonne: float,
) -> list[dict]:
    """Add PortWatch export (loaded) / import (discharged) barrels to each day; None where it has no row yet."""
    out = []
    for row in series:
        ext = external_by_day.get(date.fromisoformat(row["date"]))
        out.append(
            {
                **row,
                "ext_loaded_bbl": ext.export_tonnes * barrels_per_tonne if ext else None,
                "ext_discharged_bbl": ext.import_tonnes * barrels_per_tonne if ext else None,
                "ext_tanker_calls": ext.tanker_calls if ext else None,
            }
        )
    return out


def compare_with_external(series: list[dict]) -> Optional[dict]:
    """Our totals vs PortWatch's over the days both cover (blind days left out).

    Our side starts at the first day we saw any port call at this port in the
    window: ports added to our list later have no history before then, and counting
    those days as "we saw nothing" would understate us. A port with no events at all
    is compared over every shared day, so a port we cannot see shows up as ours = 0.

    `*_ratio` is ours / theirs: 1.0 means the two estimates agree.
    """
    first_own = next((r["date"] for r in series if r["calls_seen"] > 0), None)
    days = [
        r
        for r in series
        if r.get("ext_loaded_bbl") is not None
        and r["coverage"] != "blind"
        and (first_own is None or r["date"] >= first_own)
    ]
    if not days:
        return None

    def ratio(ours: float, theirs: float) -> Optional[float]:
        return round(ours / theirs, 2) if theirs > 0 else None

    ours_loaded = sum(r["loaded_bbl"] for r in days)
    ours_discharged = sum(r["discharged_bbl"] for r in days)
    ext_loaded = sum(r["ext_loaded_bbl"] for r in days)
    ext_discharged = sum(r["ext_discharged_bbl"] for r in days)
    return {
        "days": len(days),
        "from": days[0]["date"],
        "to": days[-1]["date"],
        "ours_loaded_bbl": ours_loaded,
        "ext_loaded_bbl": ext_loaded,
        "loaded_ratio": ratio(ours_loaded, ext_loaded),
        "ours_discharged_bbl": ours_discharged,
        "ext_discharged_bbl": ext_discharged,
        "discharged_ratio": ratio(ours_discharged, ext_discharged),
        "ours_calls_seen": sum(r["calls_seen"] for r in days),
        "ext_tanker_calls": sum(r["ext_tanker_calls"] for r in days),
    }
