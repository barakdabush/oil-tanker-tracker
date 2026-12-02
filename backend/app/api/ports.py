"""Port API endpoints."""

from typing import Optional
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func, and_, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Port, CargoEvent, Vessel
from app.schemas import PortResponse, PortListResponse, CargoEventResponse

router = APIRouter()


@router.get("", response_model=PortListResponse)
async def list_ports(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    region: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """List oil ports and terminals."""
    query = select(Port)

    if search:
        query = query.where(Port.name.ilike(f"%{search}%"))
    if region:
        query = query.where(Port.region.ilike(f"%{region}%"))

    count_q = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_q)).scalar() or 0

    query = query.order_by(Port.name).limit(limit).offset(offset)
    result = await db.execute(query)
    ports = result.scalars().all()

    return PortListResponse(
        ports=[PortResponse.model_validate(p) for p in ports],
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
                    ROUND(AVG(EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0)
                        FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL)::numeric, 1) AS avg_wait_hours,
                    ROUND(MAX(EXTRACT(EPOCH FROM (NOW() - v.state_since)) / 3600.0)
                        FILTER (WHERE v.operational_state = 'anchored_waiting' AND v.state_since IS NOT NULL)::numeric, 1) AS max_wait_hours,
                    ROUND(COALESCE(SUM(v.dwt)
                        FILTER (WHERE v.operational_state = 'anchored_waiting'), 0)::numeric, 0) AS total_dwt_waiting,
                    ROUND(COALESCE(SUM(v.dwt)
                        FILTER (WHERE v.operational_state = 'at_port'), 0)::numeric, 0) AS total_dwt_berthed,
                    pds.utilization_pct
                FROM ports p
                LEFT JOIN vessels v
                    ON v.current_port_id = p.id
                   AND v.operational_state IN ('at_port', 'anchored_waiting')
                   AND v.last_seen >= NOW() - INTERVAL '48 hours'
                LEFT JOIN port_daily_stats pds
                    ON pds.port_id = p.id
                   AND pds.stat_date = (NOW() AT TIME ZONE 'UTC')::date
                {where_clause}
                GROUP BY p.id, p.name, p.country, p.region, p.port_type, p.latitude, p.longitude, pds.utilization_pct
                HAVING COUNT(v.mmsi) > 0 OR pds.utilization_pct IS NOT NULL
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
            "avg_wait_hours": float(r.avg_wait_hours) if r.avg_wait_hours is not None else None,
            "max_wait_hours": float(r.max_wait_hours) if r.max_wait_hours is not None else None,
            "total_dwt_waiting": float(r.total_dwt_waiting or 0),
            "total_dwt_berthed": float(r.total_dwt_berthed or 0),
            "utilization_pct": float(r.utilization_pct) if r.utilization_pct is not None else None,
        }
        for r in rows
    ]


@router.get("/{port_id}", response_model=PortResponse)
async def get_port(port_id: int, db: AsyncSession = Depends(get_db)):
    """Get port detail."""
    result = await db.execute(select(Port).where(Port.id == port_id))
    port = result.scalar_one_or_none()
    if not port:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Port not found")
    return PortResponse.model_validate(port)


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
    vessels = (
        await db.execute(
            select(Vessel)
            .where(
                and_(
                    Vessel.current_port_id == port_id,
                    Vessel.operational_state.in_(["anchored_waiting", "at_port"]),
                    Vessel.last_seen >= cutoff,
                )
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

    # Sort anchored_waiting first, then longest wait duration first
    items.sort(
        key=lambda x: (
            0 if x["operational_state"] == "anchored_waiting" else 1,
            -(x["wait_hours"] if x["wait_hours"] is not None else -1.0),
        )
    )

    return {
        "port_id": port.id,
        "name": port.name,
        "total": len(items),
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
