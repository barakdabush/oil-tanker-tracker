"""Concrete port status classification, outlier separation, and worldwide summary engine.

Turns raw tanker counts and wait times into clear, trustworthy conclusions:
  - Uses **Median Wait (P50)** of the active berth queue (`< 7 days` / `168h`) as the
    primary congestion metric instead of outlier-skewed arithmetic averages.
  - Separates long-stay / parked vessels (`>= 168h`, e.g. bunker barges or floating
    storage) so a handful of 400h+ ships do not distort a port's true queue time.
  - Compares today against the **7-day median** baseline (robust against single-day
    spikes) and explicitly marks *"Not enough history"* when `< 4` baseline days exist.
  - Surfaces concrete worldwide status verdicts, regional rollups, and anomaly alerts.
"""

from __future__ import annotations

import statistics
from typing import Any, Optional

# Vessels anchored >= 7 days (168h) are typically bunker ships, laid-up vessels, or
# floating storage rather than tankers actively queuing for a loading/discharge berth.
LONG_STAY_HOURS = 168.0
MIN_BASELINE_DAYS = 4
MIN_BASELINE_QUEUE_FOR_PCT = 3
MIN_VESSELS_FOR_STATUS = 3


def classify_port_status(
    *,
    berthed_count: int,
    anchored_waiting_count: int,
    active_waiting_count: Optional[int] = None,
    long_stay_count: int = 0,
    active_median_wait_hours: Optional[float] = None,
    median_wait_hours: Optional[float] = None,
    avg_wait_hours: Optional[float] = None,
    utilization_pct: Optional[float] = None,
    history_days: int = 0,
    baseline_days: int = 0,
    prev_7d_median_waiting: Optional[float] = None,
    dwt_known_waiting_count: Optional[int] = None,
) -> dict[str, Any]:
    """Return concrete port status (`congested|elevated|normal|low_data`), reason, and data notes."""
    total = berthed_count + anchored_waiting_count
    active_q = active_waiting_count if active_waiting_count is not None else max(0, anchored_waiting_count - long_stay_count)
    typical_wait = (
        active_median_wait_hours
        if active_median_wait_hours is not None
        else median_wait_hours
    )

    queue_delta: Optional[float] = None
    queue_delta_pct: Optional[float] = None
    if baseline_days >= MIN_BASELINE_DAYS and prev_7d_median_waiting is not None:
        queue_delta = round(anchored_waiting_count - prev_7d_median_waiting, 1)
        if prev_7d_median_waiting >= MIN_BASELINE_QUEUE_FOR_PCT:
            queue_delta_pct = round((queue_delta / prev_7d_median_waiting) * 100.0, 1)

    data_notes: list[str] = []
    if baseline_days < MIN_BASELINE_DAYS:
        data_notes.append(
            f"Not enough history ({history_days}d recorded; need ≥{MIN_BASELINE_DAYS}d for 7d baseline)"
            if history_days > 0
            else "Not enough history for 7d baseline"
        )
    if long_stay_count > 0:
        data_notes.append(
            f"{long_stay_count} long-stay vessel{'s' if long_stay_count != 1 else ''} (≥7d) separated from active queue wait"
        )
    if (
        dwt_known_waiting_count is not None
        and anchored_waiting_count > 0
        and (dwt_known_waiting_count / anchored_waiting_count) < 0.5
    ):
        data_notes.append(
            f"Not enough DWT data ({dwt_known_waiting_count}/{anchored_waiting_count} known; AIS omits DWT)"
        )

    # 1. Not enough active tankers to make a reliable congestion call
    if total < MIN_VESSELS_FOR_STATUS:
        return {
            "status": "low_data",
            "status_reason": f"Not enough data ({total} tanker{'s' if total != 1 else ''} tracked)",
            "queue_delta_vs_7d": queue_delta,
            "queue_delta_pct_vs_7d": queue_delta_pct,
            "data_notes": data_notes,
        }

    # 2. Congested: meaningful queue + high median wait OR sharp surge vs 7d median
    if active_q >= 5 and typical_wait is not None and typical_wait >= 24.0:
        reason = f"High typical wait ({typical_wait:.1f}h median · {active_q} active in queue)"
        status = "congested"
    elif (
        active_q >= 5
        and queue_delta_pct is not None
        and queue_delta is not None
        and queue_delta_pct >= 35.0
        and queue_delta >= 5.0
    ):
        reason = f"Queue surge +{queue_delta_pct:.0f}% vs 7d median ({anchored_waiting_count} vs {prev_7d_median_waiting:.0f})"
        status = "congested"
    elif (
        active_q >= 5
        and utilization_pct is not None
        and utilization_pct >= 90.0
        and history_days >= 7
        and typical_wait is not None
        and typical_wait >= 12.0
    ):
        reason = f"Near peak ({utilization_pct:.0f}%) with {typical_wait:.1f}h median wait"
        status = "congested"
    # 3. Elevated: moderate wait or notable queue rise
    elif active_q >= 3 and typical_wait is not None and typical_wait >= 12.0:
        reason = f"Elevated wait ({typical_wait:.1f}h median · {active_q} active in queue)"
        status = "elevated"
    elif (
        active_q >= 3
        and queue_delta_pct is not None
        and queue_delta is not None
        and queue_delta_pct >= 15.0
        and queue_delta >= 3.0
    ):
        reason = f"Queue up +{queue_delta_pct:.0f}% vs 7d median ({anchored_waiting_count} vs {prev_7d_median_waiting:.0f})"
        status = "elevated"
    elif (
        active_q >= 5
        and utilization_pct is not None
        and utilization_pct >= 85.0
        and history_days >= 7
        and typical_wait is not None
        and typical_wait >= 6.0
    ):
        reason = f"Busy terminal ({utilization_pct:.0f}% of peak · {typical_wait:.1f}h median wait)"
        status = "elevated"
    # 4. Normal flow
    else:
        if anchored_waiting_count == 0:
            reason = f"Normal flow · no anchorage queue ({berthed_count} berthed)"
        elif typical_wait is not None:
            reason = f"Normal flow · {typical_wait:.1f}h median wait ({active_q} active in queue)"
        else:
            reason = f"Normal flow · {anchored_waiting_count} waiting, {berthed_count} berthed"
        status = "normal"

    # Note extreme mean-vs-median skew when present
    if (
        typical_wait is not None
        and typical_wait > 0
        and avg_wait_hours is not None
        and (avg_wait_hours / typical_wait) >= 2.0
    ):
        data_notes.append(
            f"Mean wait ({avg_wait_hours:.1f}h) skewed by long-stay outliers; using median ({typical_wait:.1f}h)"
        )

    return {
        "status": status,
        "status_reason": reason,
        "queue_delta_vs_7d": queue_delta,
        "queue_delta_pct_vs_7d": queue_delta_pct,
        "data_notes": data_notes,
    }


def build_global_ports_summary(
    ports: list[dict[str, Any]],
    global_trend: list[dict[str, Any]],
    global_active_median_wait_hours: Optional[float] = None,
) -> dict[str, Any]:
    """Build concrete worldwide status verdict, 7d deltas, regional rollups, and anomalies."""
    total_waiting = sum(p["anchored_waiting_count"] for p in ports)
    total_active_waiting = sum(
        p.get("active_waiting_count", p["anchored_waiting_count"]) for p in ports
    )
    total_long_stay = sum(p.get("long_stay_count", 0) for p in ports)
    total_berthed = sum(p["berthed_count"] for p in ports)

    congested = [p for p in ports if p.get("status") == "congested"]
    elevated = [p for p in ports if p.get("status") == "elevated"]
    normal = [p for p in ports if p.get("status") == "normal"]
    low_data = [p for p in ports if p.get("status") == "low_data"]

    # Worldwide comparison vs past 7 days (strictly over ports with >=4d baseline so newly added ports don't create fake jumps!)
    comparable = [
        p
        for p in ports
        if (p.get("baseline_days") or 0) >= MIN_BASELINE_DAYS
        and p.get("prev_7d_median_waiting") is not None
    ]
    comparable_waiting_now = sum(p["anchored_waiting_count"] for p in comparable)
    comparable_waiting_7d = sum(float(p["prev_7d_median_waiting"]) for p in comparable)
    comparable_berthed_now = sum(p["berthed_count"] for p in comparable)
    comparable_berthed_7d = sum(
        float(p.get("prev_7d_median_berthed") or 0.0) for p in comparable
    )

    waiting_delta_7d: Optional[float] = None
    waiting_delta_pct_7d: Optional[float] = None
    berthed_delta_7d: Optional[float] = None
    berthed_delta_pct_7d: Optional[float] = None
    if comparable and comparable_waiting_7d >= 5:
        waiting_delta_7d = round(comparable_waiting_now - comparable_waiting_7d, 1)
        waiting_delta_pct_7d = round((waiting_delta_7d / comparable_waiting_7d) * 100.0, 1)
    if comparable and comparable_berthed_7d >= 5:
        berthed_delta_7d = round(comparable_berthed_now - comparable_berthed_7d, 1)
        berthed_delta_pct_7d = round((berthed_delta_7d / comparable_berthed_7d) * 100.0, 1)

    # Fallback global median wait if not precomputed in SQL
    if global_active_median_wait_hours is None:
        meds = [
            p["active_median_wait_hours"]
            for p in ports
            if p.get("active_median_wait_hours") is not None and p.get("active_waiting_count", 0) > 0
        ]
        global_active_median_wait_hours = round(float(statistics.median(meds)), 1) if meds else None

    # Determine concrete global status
    if not ports:
        global_status = "low_data"
    elif len(congested) >= 4 or (waiting_delta_pct_7d is not None and waiting_delta_pct_7d >= 25.0):
        global_status = "congested"
    elif len(congested) >= 1 or len(elevated) >= 4 or (waiting_delta_pct_7d is not None and waiting_delta_pct_7d >= 10.0):
        global_status = "elevated"
    else:
        global_status = "normal"

    # Concrete headline
    if global_status == "low_data":
        headline = "Not enough active port data to assess global tanker congestion yet."
    else:
        status_phrase = {
            "congested": "Global oil port congestion is high",
            "elevated": "Global oil port flow is mostly steady with localized bottlenecks",
            "normal": "Global oil port flow is operating normally",
        }[global_status]
        wait_part = (
            f"typical wait {global_active_median_wait_hours:.1f}h (median)"
            if global_active_median_wait_hours is not None
            else "minimal waiting"
        )
        delta_part = ""
        if waiting_delta_pct_7d is not None:
            sign = "+" if waiting_delta_pct_7d > 0 else ""
            delta_part = f" · queue {sign}{waiting_delta_pct_7d:.0f}% vs 7d median"
        headline = f"{status_phrase} — {wait_part} across {total_waiting} waiting tankers{delta_part}."

    # Concrete takeaways (bullets)
    conclusions: list[str] = []
    if congested:
        top_names = ", ".join(p["name"] for p in congested[:4])
        extra = f" (+{len(congested) - 4} more)" if len(congested) > 4 else ""
        conclusions.append(f"Bottlenecks ({len(congested)}): {top_names}{extra}.")
    else:
        conclusions.append("No major oil terminals are currently classified as congested.")

    if waiting_delta_7d is not None and waiting_delta_pct_7d is not None:
        direction = "higher" if waiting_delta_7d > 0 else "lower" if waiting_delta_7d < 0 else "unchanged"
        sign = "+" if waiting_delta_7d > 0 else ""
        conclusions.append(
            f"Vs. past 7 days ({len(comparable)} ports with ≥{MIN_BASELINE_DAYS}d baseline): "
            f"waiting queue is {direction} ({sign}{waiting_delta_7d:.0f} tankers, {sign}{waiting_delta_pct_7d:.0f}%)."
        )
    else:
        conclusions.append("Not enough 7-day baseline history yet for a reliable worldwide delta.")

    if total_long_stay > 0:
        conclusions.append(
            f"Outlier guard active: {total_long_stay} long-stay vessels (≥7d parked/bunkering) "
            f"are tracked separately so they don't skew median queue wait times."
        )

    # Regional rollup
    by_region: dict[str, list[dict[str, Any]]] = {}
    for p in ports:
        reg = p.get("region") or "Other"
        by_region.setdefault(reg, []).append(p)

    regions: list[dict[str, Any]] = []
    for reg, rports in sorted(by_region.items(), key=lambda kv: -sum(x["anchored_waiting_count"] for x in kv[1])):
        r_waiting = sum(x["anchored_waiting_count"] for x in rports)
        r_active = sum(x.get("active_waiting_count", x["anchored_waiting_count"]) for x in rports)
        r_berthed = sum(x["berthed_count"] for x in rports)
        r_long_stay = sum(x.get("long_stay_count", 0) for x in rports)
        r_congested = [x["name"] for x in rports if x.get("status") == "congested"]
        r_elevated = [x["name"] for x in rports if x.get("status") == "elevated"]

        # Region typical wait: median of active medians weighted by active queue (approximated via port medians with active_q > 0)
        r_waits = [
            x["active_median_wait_hours"]
            for x in rports
            if x.get("active_median_wait_hours") is not None and x.get("active_waiting_count", 0) > 0
        ]
        r_med_wait = round(float(statistics.median(r_waits)), 1) if r_waits else None

        r_comp = [
            x for x in rports
            if (x.get("baseline_days") or 0) >= MIN_BASELINE_DAYS
            and x.get("prev_7d_median_waiting") is not None
        ]
        r_delta: Optional[float] = None
        r_delta_pct: Optional[float] = None
        if r_comp:
            now_sum = sum(x["anchored_waiting_count"] for x in r_comp)
            base_sum = sum(float(x["prev_7d_median_waiting"]) for x in r_comp)
            r_delta = round(now_sum - base_sum, 1)
            if base_sum >= MIN_BASELINE_QUEUE_FOR_PCT:
                r_delta_pct = round((r_delta / base_sum) * 100.0, 1)

        if r_congested:
            r_status = "congested"
        elif r_elevated:
            r_status = "elevated"
        elif sum(x["total_count"] for x in rports) < MIN_VESSELS_FOR_STATUS:
            r_status = "low_data"
        else:
            r_status = "normal"

        regions.append(
            {
                "region": reg,
                "status": r_status,
                "ports_count": len(rports),
                "anchored_waiting_count": r_waiting,
                "active_waiting_count": r_active,
                "long_stay_count": r_long_stay,
                "berthed_count": r_berthed,
                "median_wait_hours": r_med_wait,
                "queue_delta_vs_7d": r_delta,
                "queue_delta_pct_vs_7d": r_delta_pct,
                "congested_ports": r_congested,
            }
        )

    # Concrete anomalies & data quality callouts
    anomalies: list[dict[str, Any]] = []
    for p in congested[:4]:
        anomalies.append(
            {
                "type": "bottleneck",
                "severity": "high",
                "port_id": p["port_id"],
                "port_name": p["name"],
                "title": f"{p['name']} — Congested",
                "detail": p.get("status_reason") or "Elevated median wait time",
            }
        )
    for p in ports:
        if p.get("status") != "congested" and (p.get("queue_delta_pct_vs_7d") or 0) >= 25.0 and (p.get("queue_delta_vs_7d") or 0) >= 4:
            anomalies.append(
                {
                    "type": "surge",
                    "severity": "medium",
                    "port_id": p["port_id"],
                    "port_name": p["name"],
                    "title": f"{p['name']} — Queue Surge (+{p['queue_delta_pct_vs_7d']:.0f}%)",
                    "detail": f"{p['anchored_waiting_count']} waiting today vs {p['prev_7d_median_waiting']:.0f} 7d median",
                }
            )
    for p in ports:
        ls = p.get("long_stay_count", 0)
        if ls >= 3:
            anomalies.append(
                {
                    "type": "long_stay_outliers",
                    "severity": "info",
                    "port_id": p["port_id"],
                    "port_name": p["name"],
                    "title": f"{p['name']} — {ls} Long-Stay Vessels (≥7d)",
                    "detail": (
                        f"Separated from active median wait ({p.get('active_median_wait_hours')}h vs "
                        f"{p.get('avg_wait_hours')}h raw mean)"
                    ),
                }
            )

    limited_hist_ports = [p["name"] for p in ports if (p.get("baseline_days") or 0) < MIN_BASELINE_DAYS]
    if limited_hist_ports:
        anomalies.append(
            {
                "type": "data_gap",
                "severity": "info",
                "port_id": None,
                "port_name": None,
                "title": f"{len(limited_hist_ports)} Ports Have <{MIN_BASELINE_DAYS}d Baseline History",
                "detail": "Marked 'Not enough history' for 7d comparisons until more daily snapshots accumulate.",
            }
        )

    dwt_known_total = sum(p.get("dwt_known_waiting_count", 0) for p in ports)
    if total_waiting > 0 and (dwt_known_total / total_waiting) < 0.5:
        anomalies.append(
            {
                "type": "data_gap",
                "severity": "info",
                "port_id": None,
                "port_name": None,
                "title": f"DWT Coverage Limited ({round(100 * dwt_known_total / total_waiting)}%)",
                "detail": "AIS does not broadcast DWT; tonnage is shown only where external registry data exists.",
            }
        )

    return {
        "global_status": global_status,
        "headline": headline,
        "conclusions": conclusions,
        "kpis": {
            "active_ports_count": len(ports),
            "congested_count": len(congested),
            "elevated_count": len(elevated),
            "normal_count": len(normal),
            "low_data_count": len(low_data),
            "total_waiting": total_waiting,
            "total_active_waiting": total_active_waiting,
            "total_long_stay": total_long_stay,
            "total_berthed": total_berthed,
            "global_median_wait_hours": global_active_median_wait_hours,
            "waiting_delta_7d": waiting_delta_7d,
            "waiting_delta_pct_7d": waiting_delta_pct_7d,
            "berthed_delta_7d": berthed_delta_7d,
            "berthed_delta_pct_7d": berthed_delta_pct_7d,
            "comparable_ports_count": len(comparable),
            "dwt_known_waiting_count": dwt_known_total,
        },
        "regions": regions,
        "anomalies": anomalies,
        "global_trend": global_trend,
    }
