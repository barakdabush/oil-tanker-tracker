"""Chokepoint API endpoints."""

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select, func, text, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import async_session, get_db
from app.models import Chokepoint, ChokepointTransit
from app.schemas import ChokepointResponse

logger = logging.getLogger(__name__)
router = APIRouter()

# In-memory state for background chokepoint recalculation jobs
_recalc_state: dict[str, Any] = {
    "status": "idle",  # "idle" | "running" | "completed" | "failed"
    "phase": None,     # "scanning_tracks" | "recalculating_snapshots" | "done" | "error"
    "days": None,
    "vessels_processed": 0,
    "vessels_scanned": 0,
    "positions_scanned": 0,
    "inserted_total": 0,
    "snapshots_processed": 0,
    "snapshots_total": 0,
    "started_at": None,
    "finished_at": None,
    "elapsed_sec": 0.0,
    "result": None,
    "error": None,
}
_recalc_started_monotonic: Optional[float] = None
_recalc_task: Optional[asyncio.Task] = None

@router.get("/zones")
async def list_monitored_zones():
    """Bounding boxes AIS data is fetched for (what the map draws as areas of interest)."""
    from app.services.ais_ingestion import get_monitored_zones

    return get_monitored_zones()


@router.get("", response_model=List[ChokepointResponse])
async def list_chokepoints(
    hours: int = 0,
    db: AsyncSession = Depends(get_db)
):
    """List all chokepoints and calculate their dynamic congestion status based on recent transits."""
    
    # Get all chokepoints with their GeoJSON boundaries and gate lines
    chokepoints_stmt = text(
        "SELECT id, name, region, avg_daily_oil_flow_mbd, congestion_threshold, "
        "ST_AsGeoJSON(boundary_polygon) as geojson, ST_AsGeoJSON(gate_line) as gate_geojson "
        "FROM chokepoints"
    )
    chokepoints_result = await db.execute(chokepoints_stmt)
    chokepoints = chokepoints_result.all()
    
    if hours == 0:
        transit_counts_stmt = (
            select(
                ChokepointTransit.chokepoint_id,
                func.count().label("transit_count")
            )
            .group_by(ChokepointTransit.chokepoint_id)
        )
    else:
        cutoff_time = datetime.now(timezone.utc) - timedelta(hours=hours)
        transit_counts_stmt = (
            select(
                ChokepointTransit.chokepoint_id,
                func.count().label("transit_count")
            )
            .where(ChokepointTransit.entry_time >= cutoff_time)
            .group_by(ChokepointTransit.chokepoint_id)
        )
    
    transit_counts_result = await db.execute(transit_counts_stmt)
    transit_counts = {row.chokepoint_id: row.transit_count for row in transit_counts_result}
    
    response = []
    import json
    
    for cp in chokepoints:
        count = transit_counts.get(cp.id, 0)
        
        # Calculate dynamic status
        if hours == 0:
            status = "normal" # Can't meaningfully calculate congestion for 'all time' without full history span
        else:
            threshold_24h = cp.congestion_threshold or 20
            scaled_threshold = threshold_24h * (hours / 24.0)
            
            if count > scaled_threshold * 1.5:
                status = "congested"
            elif count < scaled_threshold * 0.5:
                status = "low"
            else:
                status = "normal"
            
        response.append(
            ChokepointResponse(
                id=cp.id,
                name=cp.name,
                region=cp.region,
                avg_daily_oil_flow_mbd=cp.avg_daily_oil_flow_mbd,
                congestion_threshold=cp.congestion_threshold,
                current_vessel_count=count,
                congestion_status=status,
                boundary_geojson=json.loads(cp.geojson) if cp.geojson else None,
                gate_line_geojson=json.loads(cp.gate_geojson) if cp.gate_geojson else None,
            )
        )
        
    return response

@router.get("/coverage")
async def get_coverage_confidence(
    lat_min: float = Query(22.0),
    lon_min: float = Query(48.0),
    lat_max: float = Query(30.5),
    lon_max: float = Query(62.0),
    hours: float = Query(6.0, ge=1.0, le=48.0),
    cell_deg: float = Query(0.5, ge=0.1, le=2.0),
    db: AsyncSession = Depends(get_db),
):
    """Per-cell AIS coverage confidence for a bounding box (default: Hormuz zone).

    Distinguishes "no ships" from "we could not see": cells that were busy over the
    past week but are silent now are reported as ``gone_quiet``.
    """
    from app.services.coverage_confidence import CellStats, score_cell, transit_crosscheck

    now = datetime.now(timezone.utc)
    rows = (
        await db.execute(
            text("""
                SELECT floor(latitude / :c) AS gy, floor(longitude / :c) AS gx,
                       count(DISTINCT mmsi) FILTER (WHERE time >= :recent) AS vessels_now,
                       count(DISTINCT source) FILTER (WHERE time >= :recent) AS sources_now,
                       max(time) FILTER (WHERE time >= :recent) AS newest,
                       count(DISTINCT mmsi) AS vessels_7d
                FROM vessel_positions
                WHERE time >= :week
                  AND latitude BETWEEN :lat_min AND :lat_max
                  AND longitude BETWEEN :lon_min AND :lon_max
                GROUP BY 1, 2
            """),
            {
                "c": cell_deg,
                "recent": now - timedelta(hours=hours),
                "week": now - timedelta(days=7),
                "lat_min": lat_min, "lat_max": lat_max,
                "lon_min": lon_min, "lon_max": lon_max,
            },
        )
    ).all()

    cells = []
    counts = {"high": 0, "medium": 0, "low": 0, "gone_quiet": 0, "no_data": 0}
    for r in rows:
        age = (now - r.newest).total_seconds() / 60.0 if r.newest else None
        level = score_cell(CellStats(r.vessels_now or 0, r.sources_now or 0, age, r.vessels_7d or 0))
        counts[level] += 1
        cells.append({
            "lat": round(float(r.gy) * cell_deg, 3),
            "lon": round(float(r.gx) * cell_deg, 3),
            "size_deg": cell_deg,
            "level": level,
            "vessels_now": r.vessels_now or 0,
            "sources_now": r.sources_now or 0,
            "newest_age_min": round(age, 1) if age is not None else None,
            "vessels_7d": r.vessels_7d or 0,
        })

    active = counts["high"] + counts["medium"] + counts["low"] + counts["gone_quiet"]

    # Cross-check Hormuz transit against IMF PortWatch.
    from app.models import PortWatchChokepointDaily

    hormuz = (
        await db.execute(select(Chokepoint).where(Chokepoint.name == "Strait of Hormuz"))
    ).scalar_one_or_none()
    live_count = 0
    if hormuz is not None:
        live_count = int(
            (
                await db.execute(
                    select(func.count()).select_from(ChokepointTransit).where(
                        ChokepointTransit.chokepoint_id == hormuz.id,
                        ChokepointTransit.exit_time.is_(None),
                    )
                )
            ).scalar()
            or 0
        )
    pw = (
        await db.execute(
            select(PortWatchChokepointDaily.n_total)
            .where(PortWatchChokepointDaily.portname.ilike("%Hormuz%"))
            .order_by(PortWatchChokepointDaily.date.desc())
            .limit(7)
        )
    ).scalars().all()
    pw_avg = round(sum(pw) / len(pw), 1) if pw else None

    return {
        "generated_at": now.isoformat(),
        "window_hours": hours,
        "cell_deg": cell_deg,
        "summary": {**counts, "active_cells": active},
        "crosscheck": transit_crosscheck(live_count, pw_avg, counts["gone_quiet"], active),
        "cells": cells,
    }


@router.get("/portwatch")
async def get_portwatch_chokepoint(
    portname: str = "Strait of Hormuz",
    days: int = 90,
    db: AsyncSession = Depends(get_db),
):
    """Get IMF PortWatch daily satellite-AIS transit history and baseline comparison."""
    from app.models import PortWatchChokepointDaily

    days = max(7, min(days, 365))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    baseline_cutoff = (datetime.now(timezone.utc) - timedelta(days=365)).date()

    # Recent series for requested chokepoint (case-insensitive substring match for convenience)
    series_q = (
        select(PortWatchChokepointDaily)
        .where(
            PortWatchChokepointDaily.portname.ilike(f"%{portname}%"),
            PortWatchChokepointDaily.date >= cutoff,
        )
        .order_by(PortWatchChokepointDaily.date.asc())
    )
    rows = (await db.execute(series_q)).scalars().all()

    if not rows:
        return {
            "portname": portname,
            "portid": None,
            "latest_date": None,
            "latest_total": 0,
            "latest_tanker": 0,
            "seven_day_avg_total": 0.0,
            "seven_day_avg_tanker": 0.0,
            "baseline_avg_total": 0.0,
            "throughput_pct": None,
            "series": [],
        }

    portid = rows[-1].portid
    resolved_name = rows[-1].portname

    # Baseline: 365-day average (or full stored window up to 365d)
    baseline_q = select(
        func.avg(PortWatchChokepointDaily.n_total),
        func.avg(PortWatchChokepointDaily.n_tanker),
    ).where(
        PortWatchChokepointDaily.portid == portid,
        PortWatchChokepointDaily.date >= baseline_cutoff,
    )
    base_row = (await db.execute(baseline_q)).first()
    baseline_total = float(base_row[0] or 0.0) if base_row else 0.0
    baseline_tanker = float(base_row[1] or 0.0) if base_row else 0.0

    last_7 = rows[-7:]
    avg_7_total = round(sum(r.n_total for r in last_7) / len(last_7), 1)
    avg_7_tanker = round(sum(r.n_tanker for r in last_7) / len(last_7), 1)
    latest = rows[-1]
    throughput_pct = round((latest.n_total / baseline_total) * 100.0, 1) if baseline_total > 0 else None

    return {
        "portname": resolved_name,
        "portid": portid,
        "latest_date": latest.date.isoformat(),
        "latest_total": latest.n_total,
        "latest_tanker": latest.n_tanker,
        "seven_day_avg_total": avg_7_total,
        "seven_day_avg_tanker": avg_7_tanker,
        "baseline_avg_total": round(baseline_total, 1),
        "baseline_avg_tanker": round(baseline_tanker, 1),
        "throughput_pct": throughput_pct,
        "series": [
            {
                "date": r.date.isoformat(),
                "n_total": r.n_total,
                "n_tanker": r.n_tanker,
                "n_cargo": r.n_cargo,
                "n_container": r.n_container,
                "capacity_tanker": r.capacity_tanker,
            }
            for r in rows
        ],
    }


@router.get("/portwatch/summary")
async def get_portwatch_summary(db: AsyncSession = Depends(get_db)):
    """Get latest IMF PortWatch transit snapshot across major global chokepoints."""
    query = text("""
        WITH latest AS (
            SELECT DISTINCT ON (portid)
                portid, portname, date, n_total, n_tanker, capacity_tanker
            FROM portwatch_chokepoint_daily
            ORDER BY portid, date DESC
        ),
        avg7 AS (
            SELECT portid,
                   ROUND(AVG(n_total)::numeric, 1) AS avg_7d_total,
                   ROUND(AVG(n_tanker)::numeric, 1) AS avg_7d_tanker
            FROM (
                SELECT portid, n_total, n_tanker,
                       ROW_NUMBER() OVER (PARTITION BY portid ORDER BY date DESC) AS rn
                FROM portwatch_chokepoint_daily
            ) sub
            WHERE rn <= 7
            GROUP BY portid
        )
        SELECT l.portid, l.portname, l.date, l.n_total, l.n_tanker, l.capacity_tanker,
               COALESCE(a.avg_7d_total, l.n_total) AS avg_7d_total,
               COALESCE(a.avg_7d_tanker, l.n_tanker) AS avg_7d_tanker
        FROM latest l
        LEFT JOIN avg7 a ON l.portid = a.portid
        ORDER BY l.n_tanker DESC
    """)
    rows = (await db.execute(query)).all()
    return [
        {
            "portid": r.portid,
            "portname": r.portname,
            "latest_date": r.date.isoformat(),
            "latest_total": r.n_total,
            "latest_tanker": r.n_tanker,
            "capacity_tanker": r.capacity_tanker,
            "avg_7d_total": float(r.avg_7d_total),
            "avg_7d_tanker": float(r.avg_7d_tanker),
        }
        for r in rows
    ]


def _snapshot_recalc_state() -> dict[str, Any]:
    state = dict(_recalc_state)
    if state["status"] == "running" and _recalc_started_monotonic is not None:
        state["elapsed_sec"] = round(time.monotonic() - _recalc_started_monotonic, 1)
    return state


async def _execute_recalculate(
    *,
    effective_days: Optional[int],
    replace_existing: bool,
    dry_run: bool,
    recalculate_snapshots: bool,
    max_gap_hours: Optional[float],
    update_global_state: bool = False,
) -> dict[str, Any]:
    from app.services.chokepoint_monitor import ChokepointMonitor

    def _on_progress(prog: dict[str, Any]) -> None:
        if update_global_state:
            _recalc_state["vessels_scanned"] = prog.get("vessels_scanned", 0)
            _recalc_state["vessels_processed"] = prog.get("vessels_processed", 0)
            _recalc_state["positions_scanned"] = prog.get("positions_scanned", 0)
            _recalc_state["inserted_total"] = prog.get("inserted_total", 0)

    monitor = ChokepointMonitor()
    stats = await monitor.backfill_transits(
        days=effective_days,
        replace_existing=replace_existing,
        dry_run=dry_run,
        max_gap_hours=max_gap_hours,
        on_progress=_on_progress if update_global_state else None,
    )

    snapshots_recalculated = 0
    if recalculate_snapshots and not dry_run:
        from app.models import OilMarketSnapshot
        from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder

        if update_global_state:
            _recalc_state["phase"] = "recalculating_snapshots"

        now_utc = datetime.now(timezone.utc)
        today = now_utc.date()
        yesterday = today - timedelta(days=1)

        async with async_session() as snap_db:
            if effective_days is not None:
                cutoff = (now_utc - timedelta(days=effective_days)).date()
                existing_dates = (
                    await snap_db.execute(
                        select(OilMarketSnapshot.snapshot_date)
                        .where(OilMarketSnapshot.snapshot_date >= cutoff)
                        .order_by(OilMarketSnapshot.snapshot_date.asc())
                    )
                ).scalars().all()
            else:
                existing_dates = (
                    await snap_db.execute(
                        select(OilMarketSnapshot.snapshot_date)
                        .order_by(OilMarketSnapshot.snapshot_date.asc())
                    )
                ).scalars().all()

        dates_to_recalc = sorted(set(existing_dates) | {yesterday, today})
        if update_global_state:
            _recalc_state["snapshots_total"] = len(dates_to_recalc)
            _recalc_state["snapshots_processed"] = 0

        builder = GlobalOilFeatureBuilder()
        for idx, target_date in enumerate(dates_to_recalc, start=1):
            await builder.aggregate(target_date=target_date)
            if update_global_state:
                _recalc_state["snapshots_processed"] = idx
        snapshots_recalculated = len(dates_to_recalc)

    return {
        **stats,
        "snapshots_recalculated": snapshots_recalculated,
    }


async def _run_recalculate_background(
    *,
    effective_days: Optional[int],
    replace_existing: bool,
    dry_run: bool,
    recalculate_snapshots: bool,
    max_gap_hours: Optional[float],
) -> None:
    global _recalc_started_monotonic
    try:
        result = await _execute_recalculate(
            effective_days=effective_days,
            replace_existing=replace_existing,
            dry_run=dry_run,
            recalculate_snapshots=recalculate_snapshots,
            max_gap_hours=max_gap_hours,
            update_global_state=True,
        )
        _recalc_state["status"] = "completed"
        _recalc_state["phase"] = "done"
        _recalc_state["result"] = result
        _recalc_state["error"] = None
    except Exception as exc:
        logger.exception("Background chokepoint transit recalculation failed")
        _recalc_state["status"] = "failed"
        _recalc_state["phase"] = "error"
        _recalc_state["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        _recalc_state["finished_at"] = datetime.now(timezone.utc).isoformat()
        if _recalc_started_monotonic is not None:
            _recalc_state["elapsed_sec"] = round(
                time.monotonic() - _recalc_started_monotonic, 1
            )


@router.get("/recalculate/status")
async def get_recalculate_chokepoint_status():
    """Return status and live progress of the background chokepoint recalculation job."""
    return _snapshot_recalc_state()


@router.post("/recalculate", dependencies=[Depends(require_debug_token)])
async def recalculate_chokepoint_transits(
    response: Response,
    days: Optional[int] = Query(
        30,
        ge=1,
        le=730,
        description="Replay vessel_positions from the last N days (omit with all_history=true for full history)",
    ),
    all_history: bool = Query(
        False,
        description="If true, replay all available vessel_positions history",
    ),
    replace_existing: bool = Query(
        False,
        description="If true, delete existing chokepoint_transits in the window before rebuilding; if false, only insert missed transits (idempotent)",
    ),
    dry_run: bool = Query(
        False,
        description="If true, return counts without modifying the database",
    ),
    recalculate_snapshots: bool = Query(
        False,
        description="If true (and not dry_run), also recalculate daily oil_market_snapshots for the backfilled window",
    ),
    max_gap_hours: Optional[int] = Query(
        None,
        ge=1,
        le=2160,
        description="Optional override for max AIS gap hours between consecutive points (defaults to CHOKEPOINT_MAX_CROSSING_GAP_HOURS=720)",
    ),
    background: bool = Query(
        False,
        description="If true, run recalculation asynchronously in the background and return immediately (poll GET /api/chokepoints/recalculate/status)",
    ),
):
    """Recalculate historical chokepoint transits using the hybrid polygon + gate-line algorithm."""
    global _recalc_task, _recalc_started_monotonic

    effective_days = None if all_history else days
    gap_override = float(max_gap_hours) if max_gap_hours is not None else None

    if background:
        if _recalc_task is not None and not _recalc_task.done():
            response.status_code = 202
            return _snapshot_recalc_state()

        _recalc_started_monotonic = time.monotonic()
        _recalc_state.update(
            {
                "status": "running",
                "phase": "scanning_tracks",
                "days": effective_days,
                "vessels_processed": 0,
                "vessels_scanned": 0,
                "positions_scanned": 0,
                "inserted_total": 0,
                "snapshots_processed": 0,
                "snapshots_total": 0,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "elapsed_sec": 0.0,
                "result": None,
                "error": None,
            }
        )
        _recalc_task = asyncio.create_task(
            _run_recalculate_background(
                effective_days=effective_days,
                replace_existing=replace_existing,
                dry_run=dry_run,
                recalculate_snapshots=recalculate_snapshots,
                max_gap_hours=gap_override,
            )
        )
        response.status_code = 202
        return _snapshot_recalc_state()

    return await _execute_recalculate(
        effective_days=effective_days,
        replace_existing=replace_existing,
        dry_run=dry_run,
        recalculate_snapshots=recalculate_snapshots,
        max_gap_hours=gap_override,
        update_global_state=False,
    )


@router.get("/{chokepoint_id}/outline")
async def get_chokepoint_outline(chokepoint_id: int, db: AsyncSession = Depends(get_db)):
    """Return the GeoJSON polygon for a specific chokepoint to draw on the map."""
    stmt = text("SELECT ST_AsGeoJSON(boundary_polygon) as geojson FROM chokepoints WHERE id = :id")
    result = await db.execute(stmt, {"id": chokepoint_id})
    row = result.first()
    if row and row.geojson:
        import json
        return json.loads(row.geojson)
    from fastapi import HTTPException
    raise HTTPException(status_code=404, detail="Chokepoint outline not found")
