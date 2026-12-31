#!/usr/bin/env python3
"""Read-only post-deploy smoke checks against a live Oil Tanker Tracker API."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SCALAR_TELEMETRY_KEYS = {"known_tankers", "known_short_vessels", "pending_positions"}
DARK_SEVERITY_ORDER = {"extended_dark": 0, "dark": 1, "monitoring": 2, "resolved": 3}
TRANSIENT_HTTP_CODES = {502, 503, 504}


class SmokeFailure(AssertionError):
    """Raised when a live API contract check fails."""


def fetch_json(
    url: str,
    timeout: int = 20,
    retries: int = 3,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Fetch JSON with transient-error retries and return (status_code, parsed_json)."""
    last_err: Exception | None = None
    req_headers = {"Accept": "application/json", "User-Agent": "oil-tanker-tracker-live-smoke/1.0"}
    if headers:
        req_headers.update(headers)

    for attempt in range(1, max(1, retries) + 1):
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw)
        except urllib.error.HTTPError as exc:
            body_preview = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code in TRANSIENT_HTTP_CODES and attempt < retries:
                last_err = RuntimeError(f"HTTP {exc.code} on {url}: {body_preview}")
                time.sleep(3)
                continue
            raise SmokeFailure(f"HTTP {exc.code} from {url}: {body_preview}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(3)
                continue
            raise SmokeFailure(f"Request error on {url}: {exc}") from exc

    raise SmokeFailure(f"Exhausted retries for {url}: {last_err}")


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise SmokeFailure(msg)


def check_health(base: str, timeout: int, retries: int) -> str:
    status, data = fetch_json(f"{base}/api/health", timeout=timeout, retries=retries)
    require(status == 200 and isinstance(data, dict), f"Expected dict HTTP 200, got {status}")
    require(data.get("status") == "healthy", f"Unexpected health status: {data!r}")
    return f"status={data.get('status')} service={data.get('service')}"


def check_system_health(base: str, timeout: int, retries: int) -> str:
    _, data = fetch_json(f"{base}/api/system/health", timeout=timeout, retries=retries)
    require(isinstance(data, dict), "Expected dict payload from /api/system/health")
    services = data.get("services")
    require(isinstance(services, list) and len(services) > 0, "Expected non-empty services list")
    ws = next((s for s in services if isinstance(s, dict) and s.get("name") == "websocket"), None)
    require(ws is not None, "Missing websocket entry in /api/system/health services")

    ais_sources = ws.get("ais_sources")
    require(isinstance(ais_sources, dict), f"Expected dict ais_sources, got {type(ais_sources).__name__}")
    for key, val in ais_sources.items():
        require(key not in SCALAR_TELEMETRY_KEYS, f"Scalar telemetry key leaked into ais_sources: {key}")
        require(isinstance(val, dict), f"ais_sources[{key!r}] must be a dict, got {type(val).__name__}")
        require(isinstance(val.get("connected"), bool), f"ais_sources[{key!r}].connected must be bool")

    telemetry = ws.get("telemetry")
    require(isinstance(telemetry, dict), f"Expected dict telemetry on websocket service, got {type(telemetry).__name__}")
    for key, val in telemetry.items():
        require(isinstance(val, (int, float)) and not isinstance(val, bool), f"telemetry[{key!r}] must be scalar number")

    pipelines = data.get("pipelines")
    require(isinstance(pipelines, list) and len(pipelines) > 0, "Expected non-empty pipelines list")
    return f"feeds={len(ais_sources)} telemetry_keys={sorted(telemetry.keys())} pipelines={len(pipelines)}"


def check_dashboard_and_chokepoints(base: str, timeout: int, retries: int) -> str:
    _, dash = fetch_json(f"{base}/api/analytics/dashboard", timeout=timeout, retries=retries)
    _, cps = fetch_json(f"{base}/api/alerts/chokepoints", timeout=timeout, retries=retries)
    require(isinstance(dash, dict), "Expected dict from /api/analytics/dashboard")
    require(isinstance(cps, list), "Expected list from /api/alerts/chokepoints")

    cp_congested = sum(1 for c in cps if isinstance(c, dict) and c.get("congestion_status") == "congested")
    dash_congested = dash.get("congested_chokepoints")
    require(
        dash_congested == cp_congested,
        f"Chokepoint congestion mismatch: dashboard={dash_congested} vs alerts/chokepoints={cp_congested}",
    )

    unusual = sum(1 for c in cps if isinstance(c, dict) and c.get("congestion_status") in ("low", "congested"))
    require(
        dash.get("unusual_chokepoints") == unusual,
        f"Unusual chokepoints mismatch: dashboard={dash.get('unusual_chokepoints')} vs alerts/chokepoints={unusual}",
    )

    fleet = dash.get("fleet")
    require(isinstance(fleet, dict), "Missing fleet object in dashboard")
    expected_alerts = (
        int(fleet.get("currently_dark", 0))
        + int(dash.get("ongoing_sts_events", 0))
        + unusual
        + int(dash.get("rule_alerts", 0))
    )
    require(
        dash.get("active_alerts") == expected_alerts,
        f"active_alerts mismatch: got {dash.get('active_alerts')}, expected {expected_alerts}",
    )
    return f"congested_chokepoints={cp_congested} unusual_chokepoints={unusual} active_alerts={expected_alerts}"


def check_fleet_status(base: str, timeout: int, retries: int) -> str:
    _, fs = fetch_json(f"{base}/api/analytics/fleet-status", timeout=timeout, retries=retries)
    require(isinstance(fs, dict), "Expected dict from /api/analytics/fleet-status")
    groups = (
        "in_transit", "at_port", "waiting", "stopped_at_sea", "state_unknown",
        "currently_dark", "silent_unclear", "out_of_range", "silent_not_judged",
    )
    for field in ("total_vessels", *groups, "loaded", "ballast"):
        val = fs.get(field)
        require(isinstance(val, int) and not isinstance(val, bool) and val >= 0, f"Invalid {field}: {val!r}")

    require(fs["total_vessels"] > 0, f"Expected total_vessels > 0 in live DB, got {fs['total_vessels']}")
    in_groups = sum(fs[group] for group in groups)
    require(in_groups == fs["total_vessels"], f"The groups hold {in_groups} ships, not {fs['total_vessels']}")
    require(
        fs["loaded"] + fs["ballast"] <= fs["total_vessels"],
        f"loaded ({fs['loaded']}) + ballast ({fs['ballast']}) > total_vessels ({fs['total_vessels']})",
    )
    return (
        f"total={fs['total_vessels']} transit={fs['in_transit']} port={fs['at_port']} "
        f"dark={fs['currently_dark']} loaded={fs['loaded']} ballast={fs['ballast']}"
    )


def check_sanctions(base: str, timeout: int, retries: int) -> str:
    _, data = fetch_json(f"{base}/api/analytics/sanctions?limit=50", timeout=timeout, retries=retries)
    require(isinstance(data, dict), "Expected dict from /api/analytics/sanctions")
    total_ofac = data.get("total_ofac_vessels")
    matched = data.get("matched_tracked_count")
    vessels = data.get("vessels")
    require(isinstance(total_ofac, int) and total_ofac >= 0, f"Invalid total_ofac_vessels: {total_ofac!r}")
    require(isinstance(matched, int) and matched >= 0, f"Invalid matched_tracked_count: {matched!r}")
    require(isinstance(vessels, list), "Expected vessels list in sanctions response")

    for row in vessels:
        require(isinstance(row, dict), "Expected dict row in sanctions.vessels")
        prog = row.get("program")
        require(isinstance(prog, str) and bool(prog.strip()), f"Empty sanctions program for MMSI {row.get('mmsi')}")
        require(
            "[" not in prog and "]" not in prog and ";" not in prog,
            f"Unclean sanctions program string for MMSI {row.get('mmsi')}: {prog!r}",
        )
    return f"total_ofac={total_ofac} total_uk={data.get('total_uk_vessels')} matched={matched} checked_rows={len(vessels)}"


def check_dark_fleet(base: str, timeout: int, retries: int) -> str:
    _, rows = fetch_json(f"{base}/api/alerts/dark-fleet?limit=50", timeout=timeout, retries=retries)
    require(isinstance(rows, list), "Expected list from /api/alerts/dark-fleet")
    prev_rank = (False, -1)
    named = 0
    for idx, row in enumerate(rows):
        require(isinstance(row, dict), f"Row {idx} is not a dict")
        require("vessel_name" in row, f"Missing vessel_name key on row {idx} (MMSI {row.get('mmsi')})")
        if row.get("vessel_name"):
            named += 1
        rank = (not row.get("possibly_dark"), DARK_SEVERITY_ORDER.get(str(row.get("status", "")), 99))
        require(
            rank >= prev_rank,
            f"Dark fleet not sorted with possibly dark ships first, then by severity, at index {idx}: {row.get('status')!r} after rank {prev_rank}",
        )
        prev_rank = rank
    return f"rows={len(rows)} named={named}"


def check_schedules_summary(base: str, timeout: int, retries: int) -> str:
    _, data = fetch_json(f"{base}/api/schedules/summary", timeout=timeout, retries=retries)
    require(isinstance(data, dict), "Expected dict from /api/schedules/summary")
    by_region = data.get("by_region")
    require(isinstance(by_region, list), "Expected by_region list in /api/schedules/summary")
    regions = [r.get("region") for r in by_region if isinstance(r, dict)]
    for bad in ("US Gulf", "US Gulf / Carib"):
        require(bad not in regions, f"Uncanonicalized schedule region present: {bad!r} in {regions}")
    return f"evaluated={data.get('evaluated_vessels')} regions={len(regions)}"


def check_spike_outlook(base: str, timeout: int, retries: int) -> str:
    """The one forecast that stays must answer, with the normal rate next to every chance."""
    status, data = fetch_json(f"{base}/api/forecast/spike-outlook", timeout=timeout, retries=retries)
    require(status == 200 and isinstance(data, dict), "Expected HTTP 200 dict from /api/forecast/spike-outlook")
    require("latest" in data and isinstance(data.get("backtest"), dict), "Missing latest or backtest in spike outlook")
    latest = data["latest"]
    if latest is None:
        return "no outlook yet"
    chances = latest.get("probabilities_pct") or {}
    require("climatology" in chances, "Spike outlook gives a chance without the normal rate")
    require(latest.get("headline_model") in chances, "Spike outlook has no chance for its own headline")
    return f"session={latest.get('target_date')} chances={chances}"


def check_removed_forecasts(base: str, timeout: int, retries: int) -> str:
    """The price forecasts that did not beat a simple guess must not come back."""
    paths = ("/api/forecast/bottom-line", "/api/forecast/replay", "/api/forecast/deep-scorecard", "/api/news/backtest")
    for path in paths:
        try:
            fetch_json(f"{base}{path}", timeout=timeout, retries=retries)
        except SmokeFailure as failure:
            require(str(failure).startswith("HTTP 404"), f"Expected HTTP 404 from {path}: {failure}")
        else:
            raise SmokeFailure(f"Removed forecast is back: {path}")
    return f"gone={len(paths)}"


def check_satellite_scenes(base: str, timeout: int, retries: int) -> str:
    status, data = fetch_json(
        f"{base}/api/satellite/scenes?status=processed&limit=5",
        timeout=timeout,
        retries=retries,
    )
    require(status == 200 and isinstance(data, list), "Expected HTTP 200 list from /api/satellite/scenes")
    return f"scenes={len(data)}"


def check_ports_congestion(base: str, timeout: int, retries: int) -> str:
    status, data = fetch_json(
        f"{base}/api/ports/congestion?limit=50",
        timeout=timeout,
        retries=retries,
    )
    require(status == 200 and isinstance(data, list) and len(data) > 0, "Expected non-empty list from /api/ports/congestion")
    first = data[0]
    require(isinstance(first, dict) and "port_id" in first and "name" in first, "Missing port_id/name in ports congestion row")
    return f"ports={len(data)} top={first.get('name')}"


def check_vessel_uniqueness(
    base: str,
    timeout: int,
    retries: int,
    grace_seconds: int = 0,
    poll_seconds: int = 20,
) -> str:
    """Verify vessel uniqueness, tolerating freshly ingested duplicates the self-healing worker has not yet retired.

    VesselDedupAuditWorker first runs ~120s after a backend restart and then every 30 minutes, so a ghost
    vessel ingested right after a deploy can legitimately be visible for a short while. Within
    ``grace_seconds`` a FAIL audit is re-polled; a violation that persists past the grace window still fails.
    """
    deadline = time.monotonic() + max(0, grace_seconds)
    while True:
        status, data = fetch_json(
            f"{base}/api/vessels/verify-uniqueness?active_within_hours=24",
            timeout=timeout,
            retries=retries,
        )
        require(status == 200 and isinstance(data, dict), "Expected HTTP 200 dict from /api/vessels/verify-uniqueness")
        checked = data.get("active_vessels_checked")
        require(
            isinstance(checked, int) and not isinstance(checked, bool) and checked > 0,
            f"Expected active_vessels_checked > 0, got {checked!r}",
        )
        audit_status = data.get("status")
        total_violations = data.get("total_violations")
        if audit_status == "PASS" and total_violations == 0:
            return f"status=PASS checked={checked} violations=0"
        if time.monotonic() + poll_seconds > deadline:
            break
        print(
            f"[WAIT] vessel_uniqueness: {total_violations} violation(s); re-polling in {poll_seconds}s "
            "for the dedup worker to self-heal",
            file=sys.stderr,
        )
        time.sleep(poll_seconds)

    counts = data.get("counts") or {}
    samples = {
        key: data.get(key, [])[:3]
        for key in (
            "duplicate_imos",
            "mmsi_flag_hijacks",
            "synthetic_real_duplicates",
            "synthetic_synthetic_duplicates",
            "same_name_proximity_duplicates",
            "self_sts_events",
            "spoofing_sink_sts_events",
            "bad_mmsi_sts_events",
        )
        if data.get(key)
    }
    raise SmokeFailure(
        f"Vessel uniqueness verification FAIL: status={audit_status!r} total_violations={total_violations} "
        f"counts={counts} samples={samples}"
    )


def check_debug_health(
    base: str,
    token: str,
    timeout: int,
    retries: int,
    fail_on_errors: bool,
) -> str:
    auth_headers = {"Authorization": f"Bearer {token}"}
    _, logs = fetch_json(
        f"{base}/api/debug/logs?minutes=15&level=ERROR&limit=50",
        timeout=timeout,
        retries=retries,
        headers=auth_headers,
    )
    _, stats = fetch_json(
        f"{base}/api/debug/db-stats",
        timeout=timeout,
        retries=retries,
        headers=auth_headers,
    )
    require(isinstance(stats, dict), "Expected dict from /api/debug/db-stats")
    require("tables_estimated_rows" in stats and "ais_sources_24h" in stats, "Missing expected keys in db-stats")

    log_items = logs.get("logs", []) if isinstance(logs, dict) else (logs if isinstance(logs, list) else [])
    by_service: dict[str, int] = {}
    for entry in log_items:
        if isinstance(entry, dict):
            svc = str(entry.get("service") or "unknown")
            by_service[svc] = by_service.get(svc, 0) + 1

    if fail_on_errors and len(log_items) > 0:
        raise SmokeFailure(f"Found {len(log_items)} ERROR logs in last 15m: {by_service}")

    tables = stats.get("tables_estimated_rows", {})
    sources = stats.get("ais_sources_24h", [])
    return f"errors_15m={len(log_items)} ({by_service}) db_tables={len(tables)} ais_sources_24h={len(sources)}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only live production smoke checks.")
    parser.add_argument(
        "--api-url",
        default=os.environ.get("LIVE_API_URL", "http://localhost:8000"),
        help="Base URL of live FastAPI backend (env: LIVE_API_URL)",
    )
    parser.add_argument("--timeout", type=int, default=20, help="Per-request HTTP timeout in seconds")
    parser.add_argument("--retries", type=int, default=3, help="Retries on transient network/502/503 errors")
    parser.add_argument(
        "--uniqueness-grace-seconds",
        type=int,
        default=240,
        help="Re-poll a failing vessel-uniqueness audit this long so the dedup worker can self-heal (default 240)",
    )
    parser.add_argument(
        "--debug-token",
        default=os.environ.get("ADMIN_DEBUG_TOKEN", ""),
        help="Optional /api/debug/* Bearer token (env: ADMIN_DEBUG_TOKEN)",
    )
    parser.add_argument(
        "--fail-on-debug-errors",
        action="store_true",
        help="Exit non-zero if /api/debug/logs reports any ERROR logs in the last 15 minutes",
    )
    args = parser.parse_args()

    base = args.api_url.rstrip("/")
    checks = [
        ("health", lambda: check_health(base, args.timeout, args.retries)),
        ("system_health", lambda: check_system_health(base, args.timeout, args.retries)),
        ("dashboard_chokepoints_parity", lambda: check_dashboard_and_chokepoints(base, args.timeout, args.retries)),
        ("fleet_status", lambda: check_fleet_status(base, args.timeout, args.retries)),
        ("sanctions_cleanup", lambda: check_sanctions(base, args.timeout, args.retries)),
        ("dark_fleet_ordering", lambda: check_dark_fleet(base, args.timeout, args.retries)),
        ("schedules_canonical_regions", lambda: check_schedules_summary(base, args.timeout, args.retries)),
        ("spike_outlook", lambda: check_spike_outlook(base, args.timeout, args.retries)),
        ("removed_forecasts", lambda: check_removed_forecasts(base, args.timeout, args.retries)),
        ("satellite_scenes", lambda: check_satellite_scenes(base, args.timeout, args.retries)),
        ("ports_congestion", lambda: check_ports_congestion(base, args.timeout, args.retries)),
        (
            "vessel_uniqueness",
            lambda: check_vessel_uniqueness(base, args.timeout, args.retries, args.uniqueness_grace_seconds),
        ),
    ]

    if args.debug_token:
        checks.append(
            (
                "debug_logs_and_db_stats",
                lambda: check_debug_health(
                    base,
                    args.debug_token,
                    args.timeout,
                    args.retries,
                    args.fail_on_debug_errors,
                ),
            )
        )

    failures = 0
    print(f"Running {len(checks)} live API smoke checks against {base}")
    for name, fn in checks:
        try:
            detail = fn()
            print(f"[PASS] {name}: {detail}")
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {name}: {exc}", file=sys.stderr)

    print(f"\nSummary: {len(checks) - failures}/{len(checks)} checks passed")
    return 1 if failures > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
