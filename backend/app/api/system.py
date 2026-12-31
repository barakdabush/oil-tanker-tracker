"""System health, data pipeline freshness, and centralized container logs API."""

from collections import deque
from datetime import datetime, timedelta, timezone
import os
import shutil
import time
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.services.ais_ingestion import fit_openwaters_boxes
from app.models.system_log import SystemLog

router = APIRouter()

RESOURCE_WINDOW_MINUTES = 15
_RESOURCE_HISTORY: deque[tuple[float, float, float]] = deque(maxlen=180)
_LAST_CPU_TIMES: Optional[tuple[int, int]] = None


def _read_proc_cpu_totals() -> Optional[tuple[int, int]]:
    """Read `(total_jiffies, idle_jiffies)` from Linux `/proc/stat`."""
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            line = fh.readline()
        if not line.startswith("cpu "):
            return None
        parts = [int(x) for x in line.split()[1:]]
        if len(parts) < 4:
            return None
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        return sum(parts), idle
    except OSError:
        return None


def _read_proc_meminfo() -> dict[str, int]:
    """Read key memory counters (in KiB) from Linux `/proc/meminfo`."""
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                val_parts = rest.strip().split()
                if val_parts and val_parts[0].isdigit():
                    info[key] = int(val_parts[0])
    except OSError:
        pass
    return info


def collect_server_resources() -> dict:
    """Collect host CPU, RAM, Swap, Disk, and rolling 15-minute average utilization."""
    global _LAST_CPU_TIMES
    now_ts = time.time()
    cpu_count = os.cpu_count() or 1

    try:
        load_1m, load_5m, load_15m = os.getloadavg()
    except OSError:
        load_1m = load_5m = load_15m = 0.0

    # Instant CPU% from /proc/stat delta (fallback to 1m loadavg / cores on first call)
    cpu_pct: Optional[float] = None
    cur_cpu = _read_proc_cpu_totals()
    if cur_cpu is not None:
        if _LAST_CPU_TIMES is not None:
            dt_total = cur_cpu[0] - _LAST_CPU_TIMES[0]
            dt_idle = cur_cpu[1] - _LAST_CPU_TIMES[1]
            if dt_total > 0:
                cpu_pct = round(max(0.0, min(100.0, (1.0 - dt_idle / dt_total) * 100.0)), 1)
        _LAST_CPU_TIMES = cur_cpu
    if cpu_pct is None:
        cpu_pct = round(max(0.0, min(100.0, (load_1m / cpu_count) * 100.0)), 1)

    mem = _read_proc_meminfo()
    mem_total_kb = mem.get("MemTotal", 0)
    mem_avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    mem_used_kb = max(0, mem_total_kb - mem_avail_kb)
    mem_pct = round((mem_used_kb / mem_total_kb) * 100.0, 1) if mem_total_kb > 0 else 0.0

    swap_total_kb = mem.get("SwapTotal", 0)
    swap_free_kb = mem.get("SwapFree", 0)
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)
    swap_pct = round((swap_used_kb / swap_total_kb) * 100.0, 1) if swap_total_kb > 0 else 0.0

    # Update rolling 15-minute window
    cutoff_ts = now_ts - RESOURCE_WINDOW_MINUTES * 60.0
    while _RESOURCE_HISTORY and _RESOURCE_HISTORY[0][0] < cutoff_ts:
        _RESOURCE_HISTORY.popleft()
    _RESOURCE_HISTORY.append((now_ts, cpu_pct, mem_pct))

    cpu_avg_15m = (
        round(sum(x[1] for x in _RESOURCE_HISTORY) / len(_RESOURCE_HISTORY), 1)
        if len(_RESOURCE_HISTORY) >= 2
        else round(max(0.0, min(100.0, (load_15m / cpu_count) * 100.0)), 1)
    )
    mem_avg_15m = round(sum(x[2] for x in _RESOURCE_HISTORY) / len(_RESOURCE_HISTORY), 1)

    try:
        du = shutil.disk_usage("/")
        disk_total_gb = round(du.total / (1024 ** 3), 1)
        disk_used_gb = round(du.used / (1024 ** 3), 1)
        disk_free_gb = round(du.free / (1024 ** 3), 1)
        disk_pct = round((du.used / du.total) * 100.0, 1) if du.total > 0 else 0.0
    except OSError:
        disk_total_gb = disk_used_gb = disk_free_gb = disk_pct = 0.0

    return {
        "window_minutes": RESOURCE_WINDOW_MINUTES,
        "cpu_count": cpu_count,
        "cpu_pct": cpu_pct,
        "cpu_avg_15m_pct": cpu_avg_15m,
        "load_avg_1m": round(load_1m, 2),
        "load_avg_5m": round(load_5m, 2),
        "load_avg_15m": round(load_15m, 2),
        "mem_total_gb": round(mem_total_kb / (1024 ** 2), 2),
        "mem_used_gb": round(mem_used_kb / (1024 ** 2), 2),
        "mem_available_gb": round(mem_avail_kb / (1024 ** 2), 2),
        "mem_pct": mem_pct,
        "mem_avg_15m_pct": mem_avg_15m,
        "swap_total_gb": round(swap_total_kb / (1024 ** 2), 2),
        "swap_used_gb": round(swap_used_kb / (1024 ** 2), 2),
        "swap_pct": swap_pct,
        "disk_total_gb": disk_total_gb,
        "disk_used_gb": disk_used_gb,
        "disk_free_gb": disk_free_gb,
        "disk_pct": disk_pct,
    }


async def _fetch_websocket_health() -> dict:
    """Query the websocket service /api/health over internal Docker network or localhost."""
    urls = ["http://websocket:8001/api/health", "http://localhost:8001/api/health"]
    async with httpx.AsyncClient(timeout=2.5) as client:
        for url in urls:
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return {"reachable": True, "data": resp.json()}
            except Exception:
                continue
    return {"reachable": False, "data": None}


async def _fetch_backend_health() -> bool:
    """Probe the backend API /api/health endpoint when called from an external monitor."""
    urls = ["http://backend:8000/api/health", "http://localhost:8000/api/health"]
    async with httpx.AsyncClient(timeout=2.5) as client:
        for url in urls:
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return True
            except Exception:
                continue
    return False



AIS_STREAM_RECENCY_SEC = 600.0
AIS_POLL_RECENCY_SEC = 1200.0


def _parse_optional_dt(raw: object) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _normalize_ais_sources(raw_sources: dict, now: Optional[datetime] = None) -> tuple[dict, dict]:
    """Split ais_ingestion stats into feed dicts (with derived `connected` status) and scalar telemetry."""
    ref_now = now or datetime.now(timezone.utc)
    feeds: dict[str, dict] = {}
    telemetry: dict[str, int] = {}

    for key, val in (raw_sources or {}).items():
        if isinstance(val, dict):
            last_msg_raw = val.get("last_message_at")
            last_msg_dt = _parse_optional_dt(last_msg_raw)
            recency_limit = AIS_POLL_RECENCY_SEC if key == "hormuz_now" else AIS_STREAM_RECENCY_SEC
            is_recent = (
                last_msg_dt is not None
                and (ref_now - last_msg_dt).total_seconds() <= recency_limit
            )
            connected = val.get("connected") is True or is_recent
            feeds[key] = {
                "connected": bool(connected),
                "messages_received": int(val.get("messages_received") or 0),
                "tanker_positions": int(val.get("tanker_positions") or 0),
                "last_message_at": (
                    last_msg_dt.isoformat()
                    if last_msg_dt is not None
                    else (str(last_msg_raw) if last_msg_raw else None)
                ),
            }
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            telemetry[key] = int(val)

    return feeds, telemetry


def _freshness_status(latest: Optional[datetime], stale_after_hours: float) -> str:
    if latest is None:
        return "empty"
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=timezone.utc)
    age_hours = (datetime.now(timezone.utc) - latest).total_seconds() / 3600.0
    return "healthy" if age_hours <= stale_after_hours else "stale"


def _volume_status(
    freshness: str,
    count_24h: int,
    prev_7d_total: int,
    min_ratio: float = 0.4,
    max_ratio: float = 3.0,
) -> str:
    """Downgrade a fresh pipeline to "degraded" when its last-24h volume is far off its 7-day norm.

    Catches silent partial outages (data still trickling in) and sudden over-counting, which a
    pure freshness check misses. Returns ``freshness`` unchanged when there is no baseline.
    """
    if freshness != "healthy":
        return freshness
    baseline_per_day = prev_7d_total / 7.0
    if baseline_per_day < 1.0:
        return freshness
    ratio = count_24h / baseline_per_day
    return "degraded" if (ratio < min_ratio or ratio > max_ratio) else freshness


@router.get("/health")
async def get_system_health(db: AsyncSession = Depends(get_db)):
    """Return container health, AIS source stats, and data pipeline freshness."""
    return await _build_system_health(db, check_backend=False)


async def _build_system_health(db: AsyncSession, check_backend: bool = False) -> dict:
    """Compute container health, AIS source stats, and data pipeline freshness."""
    now = datetime.now(timezone.utc)

    # 1. Database check
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    # 2. WebSocket / AIS ingestion check
    ws_info = await _fetch_websocket_health()
    ws_data = ws_info.get("data") or {}
    raw_sources = ws_data.get("sources") or {}
    ais_feeds, ais_telemetry = _normalize_ais_sources(raw_sources, now=now)

    # 3. Pipeline freshness queries
    pipelines = []
    if db_ok:
        # Vessel positions (24h count + latest timestamp)
        vp_row = (await db.execute(text("""
            SELECT (SELECT MAX(time) FROM vessel_positions) AS latest_time,
                   COUNT(*) FILTER (WHERE time > NOW() - INTERVAL '24 hours') AS count_24h,
                   COUNT(*) FILTER (WHERE time <= NOW() - INTERVAL '24 hours') AS count_prev_7d
            FROM vessel_positions
            WHERE time > NOW() - INTERVAL '8 days'
        """))).first()
        vp_latest = vp_row.latest_time if vp_row else None
        vp_24h = int(vp_row.count_24h or 0) if vp_row else 0
        pipelines.append({
            "name": "AIS Vessel Positions",
            "source": "openwaters.io + regional AIS feeds",
            "latest_at": vp_latest.isoformat() if vp_latest else None,
            "count": vp_24h,
            "count_label": "last 24h",
            "status": _volume_status(
                _freshness_status(vp_latest, 1.0), vp_24h, int(vp_row.count_prev_7d or 0) if vp_row else 0
            ),
        })

        # Chokepoint transits (detector output; zero for weeks went unnoticed before)
        ct_row = (await db.execute(text("""
            SELECT MAX(passed_at) AS latest_time,
                   COUNT(*) FILTER (WHERE passed_at > NOW() - INTERVAL '24 hours') AS count_24h,
                   COUNT(*) FILTER (WHERE passed_at <= NOW() - INTERVAL '24 hours') AS count_prev_7d
            FROM chokepoint_passages
            WHERE passed_at > NOW() - INTERVAL '8 days'
        """))).first()
        ct_latest = ct_row.latest_time if ct_row else None
        ct_24h = int(ct_row.count_24h or 0) if ct_row else 0
        pipelines.append({
            "name": "Chokepoint Transits",
            "source": "passage_monitor",
            "latest_at": ct_latest.isoformat() if ct_latest else None,
            "count": ct_24h,
            "count_label": "last 24h",
            "status": _volume_status(
                _freshness_status(ct_latest, 6.0), ct_24h, int(ct_row.count_prev_7d or 0) if ct_row else 0
            ),
        })

        # Tracked vessels
        v_row = (await db.execute(text("""
            SELECT MAX(last_seen) AS latest_time, COUNT(*) AS cnt FROM vessels
        """))).first()
        v_latest = v_row.latest_time if v_row else None
        pipelines.append({
            "name": "Tracked Tankers",
            "source": "vessels table",
            "latest_at": v_latest.isoformat() if v_latest else None,
            "count": int(v_row.cnt or 0) if v_row else 0,
            "count_label": "total",
            "status": _freshness_status(v_latest, 2.0),
        })

        # Oil prices (Yahoo Finance + EIA)
        op_row = (await db.execute(text("""
            SELECT MAX(price_date) AS latest_date, MAX(fetched_at) AS latest_fetch, COUNT(*) AS cnt
            FROM oil_prices
        """))).first()
        op_latest_dt = (
            datetime.combine(op_row.latest_date, datetime.min.time(), tzinfo=timezone.utc)
            if op_row and op_row.latest_date else None
        )
        pipelines.append({
            "name": "Oil Prices (Brent / WTI)",
            "source": "Yahoo Finance / EIA",
            "latest_at": op_row.latest_date.isoformat() if op_row and op_row.latest_date else None,
            "fetched_at": op_row.latest_fetch.isoformat() if op_row and op_row.latest_fetch else None,
            "count": int(op_row.cnt or 0) if op_row else 0,
            "count_label": "days",
            "status": _freshness_status(op_latest_dt, 84.0),  # allow weekend gap (~3.5d)
        })

        # IMF PortWatch
        pw_row = (await db.execute(text("""
            SELECT MAX(date) AS latest_date, MAX(updated_at) AS latest_fetch, COUNT(*) AS cnt
            FROM portwatch_chokepoint_daily
        """))).first()
        pw_fetch = pw_row.latest_fetch if pw_row else None
        pw_latest_dt = datetime.combine(pw_row.latest_date, datetime.min.time()) if pw_row and pw_row.latest_date else None
        pipelines.append({
            "name": "IMF PortWatch Transits",
            "source": "IMF ArcGIS (weekly ~7-9d lag)",
            "latest_at": pw_row.latest_date.isoformat() if pw_row and pw_row.latest_date else None,
            "fetched_at": pw_fetch.isoformat() if pw_fetch else None,
            "count": int(pw_row.cnt or 0) if pw_row else 0,
            "count_label": "rows",
            "status": _freshness_status(pw_latest_dt, 18 * 24.0),  # As in data_checks: weekly, and about 9 days behind
        })

        # OFAC SDN Sanctions
        ofac_row = (await db.execute(text("""
            SELECT MAX(updated_at) AS latest_fetch, COUNT(*) AS cnt FROM ofac_sanctioned_vessels
        """))).first()
        ofac_fetch = ofac_row.latest_fetch if ofac_row else None
        pipelines.append({
            "name": "OFAC SDN Sanctions",
            "source": "US Treasury SDN.CSV",
            "latest_at": ofac_fetch.isoformat() if ofac_fetch else None,
            "count": int(ofac_row.cnt or 0) if ofac_row else 0,
            "count_label": "vessels",
            "status": _freshness_status(ofac_fetch, 24.0),
        })

        # UK sanctions. The date is the one on the list itself, which can stay the same for weeks
        uk_row = (await db.execute(text("""
            SELECT list_date, checked_at, ships FROM sanctions_list_copies WHERE listed_by = 'UK'
        """))).first()
        pipelines.append({
            "name": "UK Sanctions List",
            "source": "UK government (FCDO)",
            "latest_at": uk_row.list_date.isoformat() if uk_row else None,
            "fetched_at": uk_row.checked_at.isoformat() if uk_row else None,
            "count": uk_row.ships if uk_row else 0,
            "count_label": "vessels",
            "status": _freshness_status(uk_row.checked_at if uk_row else None, 24.0),
        })

        # Dark fleet / STS / Market snapshots
        gap_row = (await db.execute(text("SELECT MAX(created_at) AS latest_at, COUNT(*) AS cnt FROM ais_gaps"))).first()
        pipelines.append({
            "name": "Dark Fleet (AIS Gaps)",
            "source": "dark_fleet_detector",
            "latest_at": gap_row.latest_at.isoformat() if gap_row and gap_row.latest_at else None,
            "count": int(gap_row.cnt or 0) if gap_row else 0,
            "count_label": "events",
            "status": "healthy" if gap_row and gap_row.cnt else "empty",
        })

        sts_row = (await db.execute(text("SELECT MAX(created_at) AS latest_at, COUNT(*) AS cnt FROM sts_events"))).first()
        pipelines.append({
            "name": "STS Transfers",
            "source": "sts_detector",
            "latest_at": sts_row.latest_at.isoformat() if sts_row and sts_row.latest_at else None,
            "count": int(sts_row.cnt or 0) if sts_row else 0,
            "count_label": "events",
            "status": "healthy" if sts_row and sts_row.cnt else "empty",
        })

        snap_row = (await db.execute(text("SELECT MAX(snapshot_date) AS latest_date, COUNT(*) AS cnt FROM oil_market_snapshots"))).first()
        pipelines.append({
            "name": "Oil Market Snapshots",
            "source": "global_oil_feature_builder",
            "latest_at": snap_row.latest_date.isoformat() if snap_row and snap_row.latest_date else None,
            "count": int(snap_row.cnt or 0) if snap_row else 0,
            "count_label": "days",
            "status": _freshness_status(
                datetime.combine(snap_row.latest_date, datetime.min.time(), tzinfo=timezone.utc)
                if snap_row and snap_row.latest_date else None,
                54.0,  # snapshot_date is yesterday UTC; 24h day + 24h cycle + 6h grace
            ),
        })

        # 4. Recent log summary per service (last 1h)
        cutoff_1h = now - timedelta(hours=1)
        log_stats_rows = (await db.execute(text("""
            SELECT service,
                   MAX(created_at) AS last_log_at,
                   COUNT(*) FILTER (WHERE level IN ('ERROR', 'CRITICAL') AND created_at >= :cutoff) AS errors_1h,
                   COUNT(*) FILTER (WHERE level = 'WARNING' AND created_at >= :cutoff) AS warnings_1h
            FROM system_logs
            GROUP BY service
        """), {"cutoff": cutoff_1h})).all()
        log_stats = {
            r.service: {
                "last_log_at": r.last_log_at.isoformat() if r.last_log_at else None,
                "errors_1h": int(r.errors_1h or 0),
                "warnings_1h": int(r.warnings_1h or 0),
            }
            for r in log_stats_rows
        }
    else:
        log_stats = {}

    scheduler_stats = log_stats.get("scheduler", {"last_log_at": None, "errors_1h": 0, "warnings_1h": 0})
    ws_stats = log_stats.get("websocket", {"last_log_at": None, "errors_1h": 0, "warnings_1h": 0})
    backend_stats = log_stats.get("backend", {"last_log_at": None, "errors_1h": 0, "warnings_1h": 0})

    backend_reachable = (await _fetch_backend_health()) if check_backend else True
    if not db_ok or not backend_reachable:
        backend_status = "down"
    elif backend_stats["errors_1h"] > 0:
        backend_status = "degraded"
    else:
        backend_status = "healthy"

    scheduler_last_dt = None
    if scheduler_stats["last_log_at"]:
        scheduler_last_dt = datetime.fromisoformat(scheduler_stats["last_log_at"])
        if scheduler_last_dt.tzinfo is None:
            scheduler_last_dt = scheduler_last_dt.replace(tzinfo=timezone.utc)
    scheduler_stale = scheduler_last_dt is None or (now - scheduler_last_dt) > timedelta(minutes=20)
    if scheduler_stale:
        scheduler_status = "down"
    elif scheduler_stats["errors_1h"] > 0:
        scheduler_status = "degraded"
    else:
        scheduler_status = "healthy"

    services = [
        {
            "name": "backend",
            "label": "Backend API",
            "status": backend_status,
            "errors_1h": backend_stats["errors_1h"],
            "warnings_1h": backend_stats["warnings_1h"],
            "last_log_at": backend_stats["last_log_at"],
        },
        {
            "name": "websocket",
            "label": "WebSocket / AIS",
            "status": "healthy" if ws_info["reachable"] and ws_stats["errors_1h"] == 0 else ("degraded" if ws_info["reachable"] else "down"),
            "errors_1h": ws_stats["errors_1h"],
            "warnings_1h": ws_stats["warnings_1h"],
            "last_log_at": ws_stats["last_log_at"],
            "ais_sources": ais_feeds,
            "telemetry": ais_telemetry,
        },
        {
            "name": "scheduler",
            "label": "Scheduler Worker",
            "status": scheduler_status,
            "errors_1h": scheduler_stats["errors_1h"],
            "warnings_1h": scheduler_stats["warnings_1h"],
            "last_log_at": scheduler_stats["last_log_at"],
        },
        {
            "name": "db",
            "label": "TimescaleDB",
            "status": "healthy" if db_ok else "down",
            "errors_1h": 0,
            "warnings_1h": 0,
            "last_log_at": now.isoformat(),
        },
    ]

    return {
        "checked_at": now.isoformat(),
        "server_resources": collect_server_resources(),
        "services": services,
        "pipelines": pipelines,
    }


@router.get("/data-checks")
async def get_data_checks(db: AsyncSession = Depends(get_db)):
    """The last result of every data check (docs/data-checks.md). ``last_run_at`` is null before its first run."""
    from app.services.data_checks.checks import CHECKS  # local import avoids circular deps
    from app.services.data_checks.runner import load_latest_runs

    runs = await load_latest_runs(db)
    checks = []
    for check in CHECKS:
        run = runs.get(check.name)
        checks.append({
            "name": check.name,
            "description": check.description,
            "schedule": check.group.name,
            "severity": check.severity,
            "status": run.status if run else "not_run_yet",
            "last_run_at": run and run.started_at,
            "duration_ms": run and run.duration_ms,
            "bad_rows": run and run.bad_rows,
            "examples": run.examples if run else [],
            "error": run and run.error,
            "failing_since": run and run.failing_since,
        })
    return {"observe_only": settings.DATA_CHECKS_OBSERVE_ONLY, "checks": checks}


@router.get("/openwaters-boxes", response_model=list[tuple[float, float, float, float]])
async def get_openwaters_boxes():
    """Where Open Waters is asked for positions: (min_lat, min_lon, max_lat, max_lon)."""
    return fit_openwaters_boxes(None)


@router.get("/logs")
async def get_system_logs(
    service: Optional[str] = Query(None, description="Filter by service: backend, websocket, scheduler"),
    level: Optional[str] = Query(None, description="Filter by level: INFO, WARNING, ERROR"),
    search: Optional[str] = Query(None, description="Search substring in message or logger"),
    limit: int = Query(150, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Return recent application & worker logs stored in system_logs."""
    query = select(SystemLog)

    if service and service.lower() != "all":
        query = query.where(SystemLog.service == service.lower())
    if level and level.upper() != "ALL":
        query = query.where(SystemLog.level == level.upper())
    if search:
        pattern = f"%{search}%"
        query = query.where(
            SystemLog.message.ilike(pattern) | SystemLog.logger_name.ilike(pattern)
        )

    query = query.order_by(desc(SystemLog.id)).limit(limit)
    rows = (await db.execute(query)).scalars().all()

    return {
        "total_returned": len(rows),
        "logs": [
            {
                "id": r.id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "service": r.service,
                "level": r.level,
                "logger_name": r.logger_name,
                "message": r.message,
            }
            for r in rows
        ],
    }
