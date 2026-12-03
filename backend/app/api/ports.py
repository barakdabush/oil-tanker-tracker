"""Port API endpoints."""

import json
from typing import Optional
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func, and_, desc, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Port, CargoEvent, Vessel
from app.schemas import PortResponse, PortListResponse, CargoEventResponse

router = APIRouter()


def _serialize_port(port: Port, berth_geojson: Optional[str], anchorage_geojson: Optional[str]) -> PortResponse:
    resp = PortResponse.model_validate(port)
    if berth_geojson:
        resp.berth_boundary_geojson = json.loads(berth_geojson)
    if anchorage_geojson:
        resp.anchorage_boundary_geojson = json.loads(anchorage_geojson)
    return resp


@router.get("", response_model=PortListResponse)
async def list_ports(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    region: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """List oil ports and terminals (including PostGIS berth/anchorage GeoJSON polygons)."""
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

    return PortListResponse(
        ports=[_serialize_port(r[0], r[1], r[2]) for r in rows],
        total=total,
    )


@router.get("/congestion")
async def get_port_congestion(
    limit: int = Query(50, ge=1, le=200),
    region: Optional[str] = Query(None, description="Optional region filter"),
    search: Optional[str] = Query(None, description="Optional port/country search filter"),
    db: AsyncSession = Depends(get_db),
):
    """Return ports ranked by current tanker fullness & anchorage queue."""
    from sqlalchemy import text

    filters = []
    params: dict = {"limit": limit}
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
                )
                SELECT
                    p.id,
                    p.name,
                    p.country,
                    p.region,
                    p.port_type,
                    p.latitude,
                    p.longitude,
                    COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'at_port') AS berthed_count,
                    COUNT(v.mmsi) FILTER (WHERE v.operational_state = 'anchored_waiting') AS anchored_waiting_count,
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
                        WHERE v.operational_state = 'anchored_waiting' AND v.dwt IS NOT NULL AND v.dwt > 0
                    ) AS dwt_known_waiting_count,
                    COUNT(v.mmsi) FILTER (
                        WHERE v.operational_state = 'at_port' AND v.dwt IS NOT NULL AND v.dwt > 0
                    ) AS dwt_known_berthed_count,
                    COALESCE(phs.history_days, 0) AS history_days,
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
                LEFT JOIN port_daily_stats pds
                    ON pds.port_id = p.id
                   AND pds.stat_date = (NOW() AT TIME ZONE 'UTC')::date
                LEFT JOIN port_history_stats phs
                    ON phs.port_id = p.id
                {where_clause}
                GROUP BY p.id, p.name, p.country, p.region, p.port_type, p.latitude, p.longitude,
                         pds.utilization_pct, phs.history_days, phs.peak_total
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

    return [
        {
            "port_id": r.id,
            "name": r.name,
            "country": r.country,
            "region": r.region,
            "port_type": r.port_type,
            "latitude": float(r.latitude) if r.latitude is not None else None,
            "longitude": float(r.longitude) if r.longitude is not None else None,
            "berthed_count": int(r.berthed_count or 0),
            "anchored_waiting_count": int(r.anchored_waiting_count or 0),
            "total_count": int((r.berthed_count or 0) + (r.anchored_waiting_count or 0)),
            "laden_waiting_count": int(r.laden_waiting_count or 0),
            "ballast_waiting_count": int(r.ballast_waiting_count or 0),
            "unknown_cargo_waiting_count": int(getattr(r, "unknown_cargo_waiting_count", 0) or 0),
            "wait_known_count": int(getattr(r, "wait_known_count", r.anchored_waiting_count) or 0),
            "avg_wait_hours": float(r.avg_wait_hours) if r.avg_wait_hours is not None else None,
            "median_wait_hours": float(r.median_wait_hours) if getattr(r, "median_wait_hours", None) is not None else None,
            "p90_wait_hours": float(r.p90_wait_hours) if getattr(r, "p90_wait_hours", None) is not None else None,
            "max_wait_hours": float(r.max_wait_hours) if r.max_wait_hours is not None else None,
            "total_dwt_waiting": float(r.total_dwt_waiting or 0),
            "total_dwt_berthed": float(r.total_dwt_berthed or 0),
            "dwt_known_waiting_count": int(getattr(r, "dwt_known_waiting_count", 0) or 0),
            "dwt_known_berthed_count": int(getattr(r, "dwt_known_berthed_count", 0) or 0),
            "history_days": int(getattr(r, "history_days", 0) or 0),
            "utilization_pct": float(r.utilization_pct) if r.utilization_pct is not None else None,
        }
        for r in rows
    ]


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


@router.get("/{port_id}/history")
async def get_port_history(
    port_id: int,
    days: int = Query(30, ge=7, le=90),
    db: AsyncSession = Depends(get_db),
):
    """Return daily historical fullness and anchorage wait time series for a port."""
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

    return {
        "port_id": port.id,
        "name": port.name,
        "country": port.country,
        "region": port.region,
        "days": days,
        "series": [
            {
                "date": r.stat_date.isoformat(),
                "berthed_count": int(r.berthed_count or 0),
                "anchored_waiting_count": int(r.anchored_waiting_count or 0),
                "avg_wait_hours": float(r.avg_wait_hours) if r.avg_wait_hours is not None else None,
                "utilization_pct": float(r.utilization_pct) if r.utilization_pct is not None else None,
            }
            for r in rows
        ],
    }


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
                "dwt": v.dwt,
                "draft": v.draft,
                "cargo_status": v.cargo_status,
                "operational_state": v.operational_state,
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
