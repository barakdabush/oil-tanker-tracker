"""Port API endpoints."""

import json
from typing import Optional
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import DateTime, cast, literal, select, func, and_, or_, desc, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Port, CargoEvent, Vessel, PortDailyStat, DataCoverageDaily, PortWatchPortDaily, PortCall, VesselStateHistory
from app.schemas import PortResponse, PortListResponse, PortOverviewResponse, CargoEventResponse
from app.api.vessels import serialize_vessels
from app.services.ship_records import is_latest_record
from app.services.port_inbound import vessels_inbound
from app.services.port_overview import port_figures, vessels_in_port
from app.utils.port_status import (
    LONG_STAY_HOURS,
    build_global_ports_summary,
    classify_port_status,
)
from app.utils.port_capacity import (
    CAPACITY_PERCENTILE,
    CAPACITY_WINDOW_DAYS,
    MIN_HISTORY_DAYS,
    berth_utilization,
)
from app.utils.port_zones import (
    classify_berth_usage_level,
    commercial_tanker_filter,
)
from app.utils.cargo import CRUDE_BARRELS_PER_TONNE, sourced_dwt
from app.utils.port_calls import WAITED_MIN_HOURS
from app.utils.port_volumes import (
    ExternalPortDay,
    PortCargoEventRow,
    attach_external_volumes,
    build_daily_port_volumes,
    compare_with_external,
    summarize_port_volumes,
)

router = APIRouter()


def _serialize_port(
    port: Port,
    berth_geojson: Optional[str],
    anchorage_geojson: Optional[str],
    *,
    live_berthed_count: int = 0,
    live_waiting_count: int = 0,
    avg_berthed_count: Optional[float] = None,
    history_capacity: Optional[int] = None,
) -> PortResponse:
    resp = PortResponse.model_validate(port)
    if berth_geojson:
        resp.berth_boundary_geojson = json.loads(berth_geojson)
    if anchorage_geojson:
        resp.anchorage_boundary_geojson = json.loads(anchorage_geojson)

    # Capacity comes from the port's own history, never a typed constant.
    resp.max_parallel_berths = history_capacity
    resp.live_berthed_count = int(live_berthed_count)
    resp.live_waiting_count = int(live_waiting_count)
    resp.avg_berthed_count = round(float(avg_berthed_count), 1) if avg_berthed_count is not None else None
    util, above_peak = berth_utilization(live_berthed_count, history_capacity)
    resp.berth_capacity_basis = "p95_daily_berthed_90d" if history_capacity else "insufficient_history"
    resp.above_typical_peak = above_peak
    if util is not None:
        resp.berth_utilization_pct = util
        resp.usage_level = classify_berth_usage_level(util)
    return resp


@router.get("", response_model=PortListResponse)
async def list_ports(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    region: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """List oil ports and terminals (including PostGIS polygons, live/avg inside counts & parallel berth capacity)."""
    base = select(Port)

    if search:
        base = base.where(Port.name.ilike(f"%{search}%"))
    if region:
        base = base.where(Port.region.ilike(f"%{region}%"))

    count_q = select(func.count()).select_from(base.subquery())
    total = (await db.execute(count_q)).scalar() or 0

    query = (
        select(
            Port,
            func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
            func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
        )
        .order_by(Port.name)
        .limit(limit)
        .offset(offset)
    )
    if search:
        query = query.where(Port.name.ilike(f"%{search}%"))
    if region:
        query = query.where(Port.region.ilike(f"%{region}%"))

    rows = (await db.execute(query)).all()
    port_ids = [r[0].id for r in rows]

    live_counts: dict[int, tuple[int, int]] = {}
    avg_stats: dict[int, Optional[float]] = {}
    capacities: dict[int, int] = {}

    if port_ids:
        now = datetime.now(timezone.utc)
        recency_cutoff = now - timedelta(hours=48)
        live_rows = (
            await db.execute(
                select(
                    Vessel.current_port_id,
                    func.count(case((Vessel.operational_state == "at_port", 1))).label("berthed"),
                    func.count(case((Vessel.operational_state == "anchored_waiting", 1))).label("waiting"),
                )
                .where(
                    Vessel.current_port_id.in_(port_ids),
                    Vessel.operational_state.in_(["at_port", "anchored_waiting"]),
                    Vessel.last_seen >= recency_cutoff,
                    commercial_tanker_filter(Vessel),
                    is_latest_record(Vessel),
                )
                .group_by(Vessel.current_port_id)
            )
        ).all()
        for lr in live_rows:
            if lr[0] is not None:
                live_counts[int(lr[0])] = (int(lr[1] or 0), int(lr[2] or 0))

        cutoff_30d = (now - timedelta(days=30)).date()
        stat_rows = (
            await db.execute(
                select(
                    PortDailyStat.port_id,
                    func.avg(PortDailyStat.berthed_count).label("avg_berthed"),
                )
                .where(
                    PortDailyStat.port_id.in_(port_ids),
                    PortDailyStat.stat_date >= cutoff_30d,
                )
                .group_by(PortDailyStat.port_id)
            )
        ).all()
        for sr in stat_rows:
            if sr[0] is not None:
                avg_stats[int(sr[0])] = float(sr[1]) if sr[1] is not None else None

        cap_rows = (
            await db.execute(
                select(
                    PortDailyStat.port_id,
                    func.count(func.distinct(PortDailyStat.stat_date)).label("days"),
                    func.percentile_disc(CAPACITY_PERCENTILE)
                    .within_group(PortDailyStat.berthed_count)
                    .label("cap"),
                )
                .where(
                    PortDailyStat.port_id.in_(port_ids),
                    PortDailyStat.stat_date >= (now - timedelta(days=CAPACITY_WINDOW_DAYS)).date(),
                )
                .group_by(PortDailyStat.port_id)
            )
        ).all()
        for cr in cap_rows:
            if cr[0] is not None and int(cr[1] or 0) >= MIN_HISTORY_DAYS and int(cr[2] or 0) > 0:
                capacities[int(cr[0])] = int(cr[2])

    serialized = []
    for r in rows:
        port_obj = r[0]
        live_b, live_w = live_counts.get(port_obj.id, (0, 0))
        avg_b = avg_stats.get(port_obj.id)
        serialized.append(
            _serialize_port(
                port_obj,
                r[1],
                r[2],
                live_berthed_count=live_b,
                live_waiting_count=live_w,
                avg_berthed_count=avg_b,
                history_capacity=capacities.get(port_obj.id),
            )
        )

    return PortListResponse(
        ports=serialized,
        total=total,
    )


def _optional_float(value) -> Optional[float]:
    return float(value) if value is not None else None


def _finished_wait_7d(r) -> dict:
    """Finished waits of calls berthed in the last 7 days (see app.services.port_wait_tracker)."""
    return {
        "finished_berthings_7d": int(getattr(r, "finished_berthings_7d", 0) or 0),
        "finished_waited_7d": int(getattr(r, "finished_waited_7d", 0) or 0),
        "finished_avg_wait_hours_7d": _optional_float(getattr(r, "finished_avg_wait_hours_7d", None)),
        "finished_median_wait_hours_7d": _optional_float(getattr(r, "finished_median_wait_hours_7d", None)),
        "finished_p90_wait_hours_7d": _optional_float(getattr(r, "finished_p90_wait_hours_7d", None)),
    }


@router.get("/congestion")
async def get_port_congestion(
    limit: int = Query(50, ge=1, le=200),
    region: Optional[str] = Query(None, description="Optional region filter"),
    search: Optional[str] = Query(None, description="Optional port/country search filter"),
    db: AsyncSession = Depends(get_db),
):
    """Return ports ranked by current tanker fullness & anchorage queue, with 7d median baselines & concrete status."""
    from sqlalchemy import text

    filters = []
    params: dict = {
        "limit": limit,
        "long_stay_hours": LONG_STAY_HOURS,
        "cap_pct": CAPACITY_PERCENTILE,
        "cap_days": CAPACITY_WINDOW_DAYS,
        "waited_min_hours": WAITED_MIN_HOURS,
    }
    if region:
        filters.append("p.region ILIKE :region")
        params["region"] = f"%{region}%"
    if search:
        filters.append("(p.name ILIKE :search OR p.country ILIKE :search)")
        params["search"] = f"%{search}%"

    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows = (
        await db.execute(
            text(f"""
                WITH port_history_stats AS (
                    SELECT
                        port_id,
                        COUNT(DISTINCT stat_date) AS history_days,
                        MAX(berthed_count + anchored_waiting_count) AS peak_total
                    FROM port_daily_stats
                    WHERE stat_date >= ((NOW() AT TIME ZONE 'UTC')::date - INTERVAL '90 days')
                    GROUP BY port_id
                ),
                berth_capacity AS (
                    SELECT
                        port_id,
                        COUNT(DISTINCT stat_date) AS capacity_days,
                        PERCENTILE_DISC(:cap_pct) WITHIN GROUP (ORDER BY berthed_count) AS history_capacity
                    FROM port_daily_stats
                    WHERE stat_date >= ((NOW() AT TIME ZONE 'UTC')::date - (:cap_days * INTERVAL '1 day'))
                    GROUP BY port_id
                ),
                past_7d AS (
                    SELECT
                        port_id,
                        COUNT(DISTINCT stat_date) AS baseline_days,
                        ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY anchored_waiting_count))::numeric, 1) AS prev_7d_median_waiting,
                        ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY berthed_count))::numeric, 1) AS prev_7d_median_berthed,
                        ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (
                            ORDER BY COALESCE(median_wait_hours, avg_wait_hours)
                        ) FILTER (WHERE COALESCE(median_wait_hours, avg_wait_hours) IS NOT NULL))::numeric, 1) AS prev_7d_median_wait_hours
                    FROM port_daily_stats
                    WHERE stat_date >= ((NOW() AT TIME ZONE 'UTC')::date - INTERVAL '7 days')
                      AND stat_date < (NOW() AT TIME ZONE 'UTC')::date
                    GROUP BY port_id
                ),
                finished_7d AS (
                    -- Finished waits (arrival to first berth), one per port call, berthed in the last 7 days
                    SELECT
                        port_id,
                        COUNT(*) AS finished_berthings_7d,
                        COUNT(*) FILTER (WHERE wait_hours >= :waited_min_hours) AS finished_waited_7d,
                        ROUND(AVG(wait_hours)::numeric, 1) AS finished_avg_wait_hours_7d,
                        ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY wait_hours))::numeric, 1) AS finished_median_wait_hours_7d,
                        ROUND((PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY wait_hours))::numeric, 1) AS finished_p90_wait_hours_7d
                    FROM port_berthings
                    WHERE arrival_known AND berth_start >= NOW() - INTERVAL '7 days'
                    GROUP BY port_id
                )
                SELECT
                    p.id,
                    p.name,
                    p.country,
                    p.region,
                    p.port_type,
                    p.latitude,
                    p.longitude,
                    bc.history_capacity,
                    bc.capacity_days,
                    COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'at_port') AS berthed_count,
                    COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'anchored_waiting') AS anchored_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting'
                          AND (
                              v.state_since IS NULL
                              OR GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0) < :long_stay_hours
                          )
                    ) AS active_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting'
                          AND v.state_since IS NOT NULL
                          AND GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0) >= :long_stay_hours
                    ) AS long_stay_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting' AND v.cargo_status = 'laden'
                    ) AS laden_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting' AND v.cargo_status = 'ballast'
                    ) AS ballast_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting'
                          AND (v.cargo_status IS NULL OR v.cargo_status = 'unknown')
                    ) AS unknown_cargo_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL
                    ) AS wait_known_count,
                    ROUND(AVG(GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0))
                        FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL)::numeric, 1) AS avg_wait_hours,
                    ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (
                        ORDER BY GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0)
                    ) FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL))::numeric, 1) AS median_wait_hours,
                    ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (
                        ORDER BY GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0)
                    ) FILTER (
                        WHERE v.operational_state = 'anchored_waiting'
                          AND v.state_since IS NOT NULL
                          AND GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0) < :long_stay_hours
                    ))::numeric, 1) AS active_median_wait_hours,
                    ROUND((PERCENTILE_CONT(0.9) WITHIN GROUP (
                        ORDER BY GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0)
                    ) FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL))::numeric, 1) AS p90_wait_hours,
                    ROUND(MAX(GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0))
                        FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL)::numeric, 1) AS max_wait_hours,
                    ROUND(COALESCE(SUM(v.dwt)
                        FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.dwt > 0), 0)::numeric, 0) AS total_dwt_waiting,
                    ROUND(COALESCE(SUM(v.dwt)
                        FILTER (WHERE v.operational_state = 'at_port' AND v.dwt > 0), 0)::numeric, 0) AS total_dwt_berthed,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'anchored_waiting' AND v.dwt > 0 AND v.dwt_source IS NOT NULL
                    ) AS dwt_known_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'at_port' AND v.dwt > 0 AND v.dwt_source IS NOT NULL
                    ) AS dwt_known_berthed_count,
                    COALESCE(phs.history_days, 0) AS history_days,
                    COALESCE(p7.baseline_days, 0) AS baseline_days,
                    p7.prev_7d_median_waiting,
                    p7.prev_7d_median_berthed,
                    p7.prev_7d_median_wait_hours,
                    COALESCE(f7.finished_berthings_7d, 0) AS finished_berthings_7d,
                    COALESCE(f7.finished_waited_7d, 0) AS finished_waited_7d,
                    f7.finished_avg_wait_hours_7d,
                    f7.finished_median_wait_hours_7d,
                    f7.finished_p90_wait_hours_7d,
                    COALESCE(
                        pds.utilization_pct,
                        CASE
                            WHEN phs.peak_total IS NOT NULL AND phs.peak_total > 0 THEN
                                ROUND(LEAST(100.0, (COUNT(v.mmsi)::numeric / GREATEST(phs.peak_total, COUNT(v.mmsi))::numeric) * 100.0), 1)
                            ELSE NULL
                        END
                    ) AS utilization_pct
                FROM ports p
                LEFT JOIN vessels v
                    ON v.current_port_id = p.id
                   AND v.operational_state IN ('at_port', 'anchored_waiting')
                   AND v.last_seen >= NOW() - INTERVAL '48 hours'
                   AND v.superseded_by_mmsi IS NULL
                LEFT JOIN port_daily_stats pds
                    ON pds.port_id = p.id
                   AND pds.stat_date = (NOW() AT TIME ZONE 'UTC')::date
                LEFT JOIN port_history_stats phs
                    ON phs.port_id = p.id
                LEFT JOIN past_7d p7
                    ON p7.port_id = p.id
                LEFT JOIN berth_capacity bc
                    ON bc.port_id = p.id
                LEFT JOIN finished_7d f7
                    ON f7.port_id = p.id
                {where_clause}
                GROUP BY p.id, p.name, p.country, p.region, p.port_type, p.latitude, p.longitude,
                         bc.history_capacity, bc.capacity_days, pds.utilization_pct, phs.history_days, phs.peak_total,
                         p7.baseline_days, p7.prev_7d_median_waiting, p7.prev_7d_median_berthed, p7.prev_7d_median_wait_hours,
                         f7.finished_berthings_7d, f7.finished_waited_7d, f7.finished_avg_wait_hours_7d,
                         f7.finished_median_wait_hours_7d, f7.finished_p90_wait_hours_7d
                HAVING COUNT(v.mmsi) > 0
                ORDER BY (
                    COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'anchored_waiting') * 2
                    + COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'at_port')
                ) DESC, p.name ASC
                LIMIT :limit
            """),
            params,
        )
    ).all()

    results = []
    for r in rows:
        berthed = int(r.berthed_count or 0)
        anchored = int(r.anchored_waiting_count or 0)
        long_stay = int(getattr(r, "long_stay_count", 0) or 0)
        active_waiting = int(getattr(r, "active_waiting_count", max(0, anchored - long_stay)) or 0)
        avg_wait = float(r.avg_wait_hours) if r.avg_wait_hours is not None else None
        median_wait = float(r.median_wait_hours) if getattr(r, "median_wait_hours", None) is not None else None
        active_median_wait = (
            float(r.active_median_wait_hours)
            if getattr(r, "active_median_wait_hours", None) is not None
            else median_wait
        )
        util_pct = float(r.utilization_pct) if r.utilization_pct is not None else None
        history_days = int(getattr(r, "history_days", 0) or 0)
        baseline_days = int(getattr(r, "baseline_days", 0) or 0)
        prev_7d_wait_cnt = (
            float(r.prev_7d_median_waiting)
            if getattr(r, "prev_7d_median_waiting", None) is not None
            else None
        )
        prev_7d_berthed_cnt = (
            float(r.prev_7d_median_berthed)
            if getattr(r, "prev_7d_median_berthed", None) is not None
            else None
        )
        prev_7d_wait_h = (
            float(r.prev_7d_median_wait_hours)
            if getattr(r, "prev_7d_median_wait_hours", None) is not None
            else None
        )
        dwt_known_waiting = int(getattr(r, "dwt_known_waiting_count", 0) or 0)
        capacity_days = int(getattr(r, "capacity_days", 0) or 0)
        max_berths = (
            int(r.history_capacity)
            if getattr(r, "history_capacity", None) and capacity_days >= MIN_HISTORY_DAYS
            else None
        )
        berth_util_pct, above_typical_peak = berth_utilization(berthed, max_berths)
        usage_level = classify_berth_usage_level(berth_util_pct)

        verdict = classify_port_status(
            berthed_count=berthed,
            anchored_waiting_count=anchored,
            active_waiting_count=active_waiting,
            long_stay_count=long_stay,
            active_median_wait_hours=active_median_wait,
            median_wait_hours=median_wait,
            avg_wait_hours=avg_wait,
            utilization_pct=util_pct,
            history_days=history_days,
            baseline_days=baseline_days,
            prev_7d_median_waiting=prev_7d_wait_cnt,
            dwt_known_waiting_count=dwt_known_waiting,
        )

        results.append(
            {
                "port_id": r.id,
                "name": r.name,
                "country": r.country,
                "region": r.region,
                "port_type": r.port_type,
                "latitude": float(r.latitude) if r.latitude is not None else None,
                "longitude": float(r.longitude) if r.longitude is not None else None,
                "berthed_count": berthed,
                "max_parallel_berths": max_berths,
                "berth_utilization_pct": berth_util_pct,
                "usage_level": usage_level,
                "berth_capacity_basis": "p95_daily_berthed_90d" if max_berths else "insufficient_history",
                "above_typical_peak": above_typical_peak,
                "anchored_waiting_count": anchored,
                "active_waiting_count": active_waiting,
                "long_stay_count": long_stay,
                "total_count": berthed + anchored,
                "laden_waiting_count": int(r.laden_waiting_count or 0),
                "ballast_waiting_count": int(r.ballast_waiting_count or 0),
                "unknown_cargo_waiting_count": int(getattr(r, "unknown_cargo_waiting_count", 0) or 0),
                "wait_known_count": int(getattr(r, "wait_known_count", anchored) or 0),
                "avg_wait_hours": avg_wait,
                "median_wait_hours": median_wait,
                "active_median_wait_hours": active_median_wait,
                "p90_wait_hours": float(r.p90_wait_hours) if getattr(r, "p90_wait_hours", None) is not None else None,
                "max_wait_hours": float(r.max_wait_hours) if r.max_wait_hours is not None else None,
                "total_dwt_waiting": float(r.total_dwt_waiting or 0),
                "total_dwt_berthed": float(r.total_dwt_berthed or 0),
                "dwt_known_waiting_count": dwt_known_waiting,
                "dwt_known_berthed_count": int(getattr(r, "dwt_known_berthed_count", 0) or 0),
                "history_days": history_days,
                "baseline_days": baseline_days,
                "prev_7d_median_waiting": prev_7d_wait_cnt,
                "prev_7d_median_berthed": prev_7d_berthed_cnt,
                "prev_7d_median_wait_hours": prev_7d_wait_h,
                "utilization_pct": util_pct,
                **_finished_wait_7d(r),
                **verdict,
            }
        )

    return results


@router.get("/summary")
async def get_ports_summary(
    days: int = Query(14, ge=7, le=30),
    db: AsyncSession = Depends(get_db),
):
    """Return worldwide port status verdict, today-vs-past-days trend, regional rollups, and anomalies."""
    from sqlalchemy import text

    ports = await get_port_congestion(limit=200, region=None, search=None, db=db)

    global_med_row = (
        await db.execute(
            text("""
                SELECT
                    ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (
                        ORDER BY GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - state_since)) / 3600.0)
                    ))::numeric, 1) AS active_median_wait_hours
                FROM vessels
                WHERE current_port_id IS NOT NULL
                  AND superseded_by_mmsi IS NULL
                  AND operational_state = 'anchored_waiting'
                  AND state_since IS NOT NULL
                  AND last_seen >= NOW() - INTERVAL '48 hours'
                  AND GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - state_since)) / 3600.0) < :long_stay_hours
            """),
            {"long_stay_hours": LONG_STAY_HOURS},
        )
    ).one_or_none()
    global_active_med = (
        float(global_med_row.active_median_wait_hours)
        if global_med_row and global_med_row.active_median_wait_hours is not None
        else None
    )

    trend_rows = (
        await db.execute(
            text("""
                SELECT
                    stat_date,
                    SUM(berthed_count) AS berthed_count,
                    SUM(anchored_waiting_count) AS anchored_waiting_count,
                    COUNT(DISTINCT port_id) FILTER (
                        WHERE (berthed_count + anchored_waiting_count) > 0
                    ) AS active_ports_count,
                    ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (
                        ORDER BY COALESCE(median_wait_hours, avg_wait_hours)
                    ) FILTER (
                        WHERE anchored_waiting_count > 0
                          AND COALESCE(median_wait_hours, avg_wait_hours) IS NOT NULL
                    ))::numeric, 1) AS median_wait_hours
                FROM port_daily_stats
                WHERE stat_date >= ((NOW() AT TIME ZONE 'UTC')::date - (:days * INTERVAL '1 day'))
                GROUP BY stat_date
                ORDER BY stat_date ASC
            """),
            {"days": days},
        )
    ).all()

    global_trend = [
        {
            "date": r.stat_date.isoformat(),
            "berthed_count": int(r.berthed_count or 0),
            "anchored_waiting_count": int(r.anchored_waiting_count or 0),
            "active_ports_count": int(r.active_ports_count or 0),
            "median_wait_hours": float(r.median_wait_hours) if r.median_wait_hours is not None else None,
        }
        for r in trend_rows
    ]

    summary = build_global_ports_summary(
        ports=ports,
        global_trend=global_trend,
        global_active_median_wait_hours=global_active_med,
    )
    summary["ports"] = ports
    return summary


async def _coverage_rows(db: AsyncSession, since):
    """Rows of the data-coverage ledger (which days were ok / partial / blind) since `since`."""
    from sqlalchemy import text

    rows = (
        await db.execute(
            text(
                """
                SELECT stat_date, status, reason, positions_count, distinct_vessels, active_hours,
                       baseline_vessels, vessel_ratio, port_stats_ports, port_stats_source
                FROM data_coverage_daily WHERE stat_date >= :since ORDER BY stat_date
                """
            ),
            {"since": since},
        )
    ).all()
    return [
        {
            "date": r.stat_date.isoformat(),
            "status": r.status,
            "reason": r.reason,
            "positions": int(r.positions_count),
            "vessels": int(r.distinct_vessels),
            "active_hours": int(r.active_hours),
            "baseline_vessels": r.baseline_vessels,
            "vessel_ratio": float(r.vessel_ratio) if r.vessel_ratio is not None else None,
            "port_stats_ports": int(r.port_stats_ports),
            "port_stats_source": r.port_stats_source,
        }
        for r in rows
    ]


@router.get("/coverage")
async def get_data_coverage(
    days: int = Query(400, ge=7, le=800),
    status: Optional[str] = Query(None, pattern="^(ok|partial|blind)$"),
    db: AsyncSession = Depends(get_db),
):
    """Per-day data-coverage ledger: on which dates the tracker was blind / partial / ok."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    rows = await _coverage_rows(db, since)
    if status:
        rows = [r for r in rows if r["status"] == status]
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"days": days, "counts": counts, "coverage": rows}


@router.get("/trends")
async def get_ports_trends(
    days: int = Query(30, ge=7, le=400),
    port_ids: Optional[str] = Query(None, description="Comma-separated port ids; omit for all ports"),
    db: AsyncSession = Depends(get_db),
):
    """Daily per-port time series for every port (one request, long format).

    Used by the Ports page multi-port trend chart: the client picks a metric
    and which ports to draw as lines.
    """
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    conditions = [PortDailyStat.stat_date >= cutoff_date]
    if port_ids:
        try:
            ids = [int(x) for x in port_ids.split(",") if x.strip()]
        except ValueError:
            from fastapi import HTTPException
            raise HTTPException(status_code=422, detail="port_ids must be comma-separated integers")
        if ids:
            conditions.append(PortDailyStat.port_id.in_(ids))

    rows = (
        await db.execute(
            select(PortDailyStat, Port.name, Port.country, Port.region)
            .join(Port, Port.id == PortDailyStat.port_id)
            .where(and_(*conditions))
            .order_by(PortDailyStat.stat_date.asc(), PortDailyStat.port_id.asc())
        )
    ).all()

    ports: dict[int, dict] = {}
    series = []
    for stat, name, country, region in rows:
        ports.setdefault(
            stat.port_id,
            {"port_id": stat.port_id, "name": name, "country": country, "region": region},
        )
        berthed = int(stat.berthed_count or 0)
        waiting = int(stat.anchored_waiting_count or 0)
        series.append(
            {
                "date": stat.stat_date.isoformat(),
                "port_id": stat.port_id,
                "berthed_count": berthed,
                "anchored_waiting_count": waiting,
                "total_count": berthed + waiting,
                "avg_wait_hours": float(stat.avg_wait_hours) if stat.avg_wait_hours is not None else None,
                "median_wait_hours": float(stat.median_wait_hours) if stat.median_wait_hours is not None else None,
                "utilization_pct": float(stat.utilization_pct) if stat.utilization_pct is not None else None,
                "data_source": getattr(stat, "data_source", None) or "live",
            }
        )

    return {
        "days": days,
        "ports": list(ports.values()),
        "series": series,
        "coverage": await _coverage_rows(db, cutoff_date),
    }


@router.get("/{port_id}", response_model=PortResponse)
async def get_port(port_id: int, db: AsyncSession = Depends(get_db)):
    """Get port detail."""
    row = (
        await db.execute(
            select(
                Port,
                func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
                func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
            ).where(Port.id == port_id)
        )
    ).one_or_none()
    if not row:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Port not found")
    return _serialize_port(row[0], row[1], row[2])


@router.get("/{port_id}/overview", response_model=PortOverviewResponse)
async def get_port_overview(port_id: int, db: AsyncSession = Depends(get_db)):
    """Ships inside, waiting at and heading to this port, with each figure against its median."""
    port = await db.get(Port, port_id)
    if port is None:
        raise HTTPException(status_code=404, detail="Port not found")

    now = datetime.now(timezone.utc)
    in_port = await vessels_in_port(db, port_id, now)
    inbound = await vessels_inbound(db, port_id, now)
    return PortOverviewResponse(
        port_id=port.id,
        name=port.name,
        vessels=await serialize_vessels(db, in_port + inbound),
        **await port_figures(db, port_id, in_port, len(inbound), now),
    )


@router.get("/{port_id}/history")
async def get_port_history(
    port_id: int,
    days: int = Query(30, ge=7, le=90),
    db: AsyncSession = Depends(get_db),
):
    """Daily series for a port, by UTC day.

    Two kinds of wait per day: the end-of-day snapshot of ships still at anchor
    (`avg_wait_hours`, `median_wait_hours`: time waited so far), and the finished waits
    of calls that berthed that day (`finished_*`: arrival to first berth, once per call).
    """
    from fastapi import HTTPException
    from app.models import PortDailyStat

    port = (await db.execute(select(Port).where(Port.id == port_id))).scalar_one_or_none()
    if not port:
        raise HTTPException(status_code=404, detail="Port not found")

    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    rows = (
        await db.execute(
            select(PortDailyStat)
            .where(
                and_(
                    PortDailyStat.port_id == port_id,
                    PortDailyStat.stat_date >= cutoff_date,
                )
            )
            .order_by(PortDailyStat.stat_date.asc())
        )
    ).scalars().all()

    finished = await _finished_waits_by_day(db, port_id, cutoff_date)
    snapshots = {r.stat_date: r for r in rows}

    return {
        "port_id": port.id,
        "name": port.name,
        "country": port.country,
        "region": port.region,
        "days": days,
        "series": [
            {"date": day.isoformat(), **_snapshot_fields(snapshots.get(day)), **_finished_fields(finished.get(day))}
            for day in sorted(snapshots.keys() | finished.keys())
        ],
    }


def _snapshot_fields(r) -> dict:
    """End-of-UTC-day snapshot of ships in port (no row: the port was empty)."""
    return {
        "berthed_count": int(r.berthed_count or 0) if r else 0,
        "anchored_waiting_count": int(r.anchored_waiting_count or 0) if r else 0,
        "avg_wait_hours": _optional_float(r.avg_wait_hours) if r else None,
        "median_wait_hours": _optional_float(getattr(r, "median_wait_hours", None)) if r else None,
        "utilization_pct": _optional_float(r.utilization_pct) if r else None,
    }


def _finished_fields(r) -> dict:
    """Finished waits of calls that berthed that UTC day."""
    return {
        "berthings": int(r.berthings or 0) if r else 0,
        "waited_berthings": int(r.waited_berthings or 0) if r else 0,
        "unknown_arrival_berthings": int(r.unknown_arrival_berthings or 0) if r else 0,
        "finished_avg_wait_hours": _optional_float(r.avg_wait_hours) if r else None,
        "finished_median_wait_hours": _optional_float(r.median_wait_hours) if r else None,
        "finished_p90_wait_hours": _optional_float(r.p90_wait_hours) if r else None,
    }


async def _finished_waits_by_day(db: AsyncSession, port_id: int, cutoff_date) -> dict:
    """`{UTC berth day: row}` of finished-wait aggregates for one port.

    Calls whose arrival is unknown (ship appeared after an AIS silence) are counted but
    left out of the wait figures, as their wait is only a lower bound.
    """
    from sqlalchemy import text

    rows = (
        await db.execute(
            text("""
                SELECT
                    (berth_start AT TIME ZONE 'UTC')::date AS day,
                    COUNT(*) FILTER (WHERE arrival_known) AS berthings,
                    COUNT(*) FILTER (WHERE arrival_known AND wait_hours >= :waited_min_hours) AS waited_berthings,
                    COUNT(*) FILTER (WHERE NOT arrival_known) AS unknown_arrival_berthings,
                    ROUND((AVG(wait_hours) FILTER (WHERE arrival_known))::numeric, 1) AS avg_wait_hours,
                    ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY wait_hours)
                        FILTER (WHERE arrival_known))::numeric, 1) AS median_wait_hours,
                    ROUND((PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY wait_hours)
                        FILTER (WHERE arrival_known))::numeric, 1) AS p90_wait_hours
                FROM port_berthings
                WHERE port_id = :port_id
                  AND berth_start >= :cutoff
                GROUP BY 1
            """),
            {
                "port_id": port_id,
                "cutoff": datetime.combine(cutoff_date, datetime.min.time(), timezone.utc),
                "waited_min_hours": WAITED_MIN_HOURS,
            },
        )
    ).all()
    return {r.day: r for r in rows}


@router.get("/{port_id}/vessels")
async def get_port_vessels(
    port_id: int,
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Return live tankers currently anchored waiting or berthed at a port."""
    from fastapi import HTTPException

    port = (await db.execute(select(Port).where(Port.id == port_id))).scalar_one_or_none()
    if not port:
        raise HTTPException(status_code=404, detail="Port not found")

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=48)
    base_filter = and_(
        Vessel.current_port_id == port_id,
        Vessel.operational_state.in_(["anchored_waiting", "at_port"]),
        Vessel.last_seen >= cutoff,
        commercial_tanker_filter(Vessel),
        is_latest_record(Vessel),
    )

    total = (
        await db.execute(select(func.count()).select_from(Vessel).where(base_filter))
    ).scalar() or 0

    vessels = (
        await db.execute(
            select(Vessel)
            .where(base_filter)
            .order_by(
                case((Vessel.operational_state == "anchored_waiting", 0), else_=1).asc(),
                Vessel.state_since.asc().nulls_last(),
                Vessel.mmsi.asc(),
            )
            .limit(limit)
        )
    ).scalars().all()

    items = []
    for v in vessels:
        wait_hours = None
        if v.state_since is not None:
            since = v.state_since if v.state_since.tzinfo else v.state_since.replace(tzinfo=timezone.utc)
            wait_hours = round(max(0.0, (now - since).total_seconds() / 3600.0), 1)
        items.append(
            {
                "mmsi": v.mmsi,
                "name": v.name,
                "flag": v.flag,
                "dwt": sourced_dwt(v.dwt, v.dwt_source),
                "draft": v.draft,
                "cargo_status": v.cargo_status,
                "operational_state": v.operational_state,
                "state_reason": getattr(v, "state_reason", None),
                "state_since": v.state_since.isoformat() if v.state_since else None,
                "wait_hours": wait_hours,
                "last_speed": v.last_speed,
                "last_seen": v.last_seen.isoformat() if v.last_seen else None,
                "destination": v.destination,
            }
        )

    # Keep deterministic sort in Python as well (handles unit tests with unsorted mock rows)
    items.sort(
        key=lambda x: (
            0 if x["operational_state"] == "anchored_waiting" else 1,
            -(x["wait_hours"] if x["wait_hours"] is not None else -1.0),
        )
    )

    return {
        "port_id": port.id,
        "name": port.name,
        "total": int(total),
        "returned": len(items),
        "vessels": items,
    }


@router.get("/{port_id}/activity", response_model=list[CargoEventResponse])
async def get_port_activity(
    port_id: int,
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
):
    """Get recent vessel activity at a port."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    query = (
        select(CargoEvent)
        .where(and_(CargoEvent.port_id == port_id, CargoEvent.created_at > cutoff))
        .order_by(desc(CargoEvent.created_at))
        .limit(100)
    )
    result = await db.execute(query)
    events = result.scalars().all()
    return [CargoEventResponse.model_validate(e) for e in events]


@router.get("/{port_id}/volumes")
async def get_port_volumes(
    port_id: int,
    days: int = Query(30, ge=7, le=180),
    db: AsyncSession = Depends(get_db),
):
    """Barrels loaded and discharged per UTC day, from tanker draft changes during port calls.

    Days are bucketed by departure time. `calls_seen` counts every port call we saw,
    including those whose draft showed no cargo change. Each day carries the tracker's coverage status:
    on `blind` days a zero means "not seen", not "nothing moved".
    """
    port = await db.get(Port, port_id)
    if port is None:
        raise HTTPException(status_code=404, detail="Port not found")

    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days - 1)
    since = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    event_time = func.coalesce(CargoEvent.departure_time, CargoEvent.created_at)

    event_rows = (
        await db.execute(
            select(event_time, CargoEvent.event_type, CargoEvent.estimated_volume_barrels)
            .where(and_(CargoEvent.port_id == port_id, event_time >= since))
        )
    ).all()
    coverage_rows = (
        await db.execute(
            select(DataCoverageDaily.stat_date, DataCoverageDaily.status)
            .where(DataCoverageDaily.stat_date >= start)
        )
    ).all()
    call_departures = (
        await db.execute(
            select(PortCall.departure_time).where(
                and_(PortCall.port_id == port_id, PortCall.departure_time >= since)
            )
        )
    ).scalars().all()

    # First moment in the window a tanker was recorded at this port (any state with this port_id).
    first_presence = (
        await db.execute(
            select(func.min(func.greatest(VesselStateHistory.started_at, cast(literal(since), DateTime(timezone=True))))).where(
                and_(
                    VesselStateHistory.port_id == port_id,
                    VesselStateHistory.started_at <= datetime.now(timezone.utc),
                    or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at >= since),
                )
            )
        )
    ).scalar()
    tracked_since = first_presence.astimezone(timezone.utc).date() if first_presence else None

    series = build_daily_port_volumes(
        (
            PortCargoEventRow(day=t.astimezone(timezone.utc).date(), event_type=kind, barrels=bbl)
            for t, kind, bbl in event_rows
        ),
        start,
        end,
        {d: status for d, status in coverage_rows},
        (t.astimezone(timezone.utc).date() for t in call_departures),
        tracked_since=tracked_since,
        port_tracking_known=True,
    )
    summary = summarize_port_volumes(series)

    external = None
    if port.portwatch_portid:
        ext_rows = (
            await db.execute(
                select(PortWatchPortDaily).where(
                    and_(PortWatchPortDaily.portid == port.portwatch_portid, PortWatchPortDaily.date >= start)
                )
            )
        ).scalars().all()
        latest_ext = (
            await db.execute(
                select(func.max(PortWatchPortDaily.date)).where(PortWatchPortDaily.portid == port.portwatch_portid)
            )
        ).scalar()
        series = attach_external_volumes(
            series,
            {r.date: ExternalPortDay(r.portcalls_tanker, r.import_tanker_t, r.export_tanker_t) for r in ext_rows},
            CRUDE_BARRELS_PER_TONNE,
        )
        external = {
            "source": "IMF PortWatch",
            "portid": port.portwatch_portid,
            "portname": ext_rows[0].portname if ext_rows else None,
            "latest_date": latest_ext.isoformat() if latest_ext else None,
            "barrels_per_tonne": round(CRUDE_BARRELS_PER_TONNE, 2),
            "comparison": compare_with_external(series),
        }

    return {
        "port_id": port.id,
        "port_name": port.name,
        "country": port.country,
        "days": days,
        "method": "draft_change",
        "tracked_since": tracked_since.isoformat() if tracked_since else None,
        "summary": summary,
        "external": external,
        "series": series,
    }
