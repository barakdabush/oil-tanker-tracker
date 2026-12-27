"""Global vessel schedule & delay analytics API endpoints."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.schedule import UnlocodePort, VesselSchedule
from app.models.vessel import Vessel
from app.schemas.schedule import (
    DelayedVesselItem,
    DelayedVesselListResponse,
    GlobalScheduleSummaryResponse,
    PortDelayStat,
    RegionalDelayStat,
)
from app.services.ship_records import is_latest_record
from app.services.destination_resolver import REGION_CANONICAL_MAP, normalize_region
from app.utils.cargo import sourced_dwt
from app.utils.port_zones import commercial_tanker_filter

router = APIRouter()

EVALUATED_STATUSES = ("on_time", "slight_delay", "delayed", "overdue")
DELAYED_STATUSES = ("slight_delay", "delayed", "overdue")


def _region_filter_clause(region: str):
    canonical = normalize_region(region)
    aliases = [raw for raw, target in REGION_CANONICAL_MAP.items() if target == canonical]
    if canonical not in aliases:
        aliases.append(canonical)
    if len(aliases) > 1:
        return UnlocodePort.region.in_(aliases)
    return UnlocodePort.region == region


@router.get("/summary", response_model=GlobalScheduleSummaryResponse)
async def get_global_schedule_summary(
    hours: int = Query(24, ge=1, le=168, description="Active vessel recency window in hours"),
    cargo_status: Optional[str] = Query(None, description="Optional filter: laden, ballast"),
    db: AsyncSession = Depends(get_db),
):
    """Return global and regional on-time vs. delayed vessel KPIs."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    base_conds = [Vessel.last_seen >= cutoff, commercial_tanker_filter(Vessel), is_latest_record(Vessel)]
    if cargo_status in ("laden", "ballast"):
        base_conds.append(Vessel.cargo_status == cargo_status)

    total_active = (
        await db.execute(select(func.count()).select_from(Vessel).where(and_(*base_conds)))
    ).scalar() or 0

    rows = (
        await db.execute(
            select(
                VesselSchedule.schedule_status,
                func.count().label("cnt"),
                func.avg(
                    case(
                        (
                            and_(
                                VesselSchedule.schedule_status.in_(DELAYED_STATUSES),
                                VesselSchedule.delay_hours > 0,
                            ),
                            VesselSchedule.delay_hours,
                        ),
                        else_=None,
                    )
                ).label("avg_delay"),
                func.sum(
                    case(
                        (
                            VesselSchedule.schedule_status.in_(DELAYED_STATUSES),
                            func.coalesce(Vessel.dwt, 0.0),
                        ),
                        else_=0.0,
                    )
                ).label("delayed_dwt"),
            )
            .join(Vessel, Vessel.mmsi == VesselSchedule.mmsi)
            .where(and_(*base_conds))
            .group_by(VesselSchedule.schedule_status)
        )
    ).all()

    status_counts: dict[str, int] = {}
    delayed_dwt_total = 0.0
    weighted_delay_sum = 0.0
    weighted_delay_cnt = 0

    for status, cnt, avg_d, dwt_sum in rows:
        status_counts[status] = int(cnt or 0)
        delayed_dwt_total += float(dwt_sum or 0.0)
        if status in DELAYED_STATUSES and avg_d is not None and cnt:
            weighted_delay_sum += float(avg_d) * int(cnt)
            weighted_delay_cnt += int(cnt)

    on_time = status_counts.get("on_time", 0)
    slight_delay = status_counts.get("slight_delay", 0)
    delayed = status_counts.get("delayed", 0)
    overdue = status_counts.get("overdue", 0)
    arrived = status_counts.get("arrived", 0)
    for_orders = status_counts.get("for_orders", 0)
    stale_eta = status_counts.get("stale_eta", 0)
    unmapped = status_counts.get("unmapped", 0)

    evaluated = on_time + slight_delay + delayed + overdue
    delayed_all = slight_delay + delayed + overdue
    on_time_pct = round((on_time / evaluated) * 100.0, 1) if evaluated > 0 else 0.0
    delayed_pct = round((delayed_all / evaluated) * 100.0, 1) if evaluated > 0 else 0.0
    avg_delay = round(weighted_delay_sum / weighted_delay_cnt, 1) if weighted_delay_cnt > 0 else None

    # Regional breakdown (only evaluated in-transit/scheduled vessels with resolved region)
    reg_rows = (
        await db.execute(
            select(
                UnlocodePort.region,
                func.count().label("total"),
                func.count().filter(VesselSchedule.schedule_status == "on_time").label("on_time"),
                func.count().filter(VesselSchedule.schedule_status == "slight_delay").label("slight_delay"),
                func.count().filter(VesselSchedule.schedule_status == "delayed").label("delayed"),
                func.count().filter(VesselSchedule.schedule_status == "overdue").label("overdue"),
                func.avg(
                    case(
                        (
                            and_(
                                VesselSchedule.schedule_status.in_(DELAYED_STATUSES),
                                VesselSchedule.delay_hours > 0,
                            ),
                            VesselSchedule.delay_hours,
                        ),
                        else_=None,
                    )
                ).label("avg_delay"),
                func.sum(
                    case(
                        (
                            VesselSchedule.schedule_status.in_(DELAYED_STATUSES),
                            func.coalesce(Vessel.dwt, 0.0),
                        ),
                        else_=0.0,
                    )
                ).label("delayed_dwt"),
            )
            .join(Vessel, Vessel.mmsi == VesselSchedule.mmsi)
            .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
            .where(
                and_(*base_conds),
                VesselSchedule.schedule_status.in_(EVALUATED_STATUSES),
            )
            .group_by(UnlocodePort.region)
            .order_by(desc("total"))
        )
    ).all()

    merged_regions: dict[str, dict] = {}
    for r in reg_rows:
        canon = normalize_region(r.region)
        bucket = merged_regions.setdefault(
            canon,
            {
                "total": 0,
                "on_time": 0,
                "slight_delay": 0,
                "delayed": 0,
                "overdue": 0,
                "delay_weighted_sum": 0.0,
                "delay_weight_cnt": 0,
                "delayed_dwt": 0.0,
            },
        )
        delayed_row_cnt = int(r.slight_delay or 0) + int(r.delayed or 0) + int(r.overdue or 0)
        bucket["total"] += int(r.total or 0)
        bucket["on_time"] += int(r.on_time or 0)
        bucket["slight_delay"] += int(r.slight_delay or 0)
        bucket["delayed"] += int(r.delayed or 0)
        bucket["overdue"] += int(r.overdue or 0)
        bucket["delayed_dwt"] += float(r.delayed_dwt or 0.0)
        if r.avg_delay is not None and delayed_row_cnt > 0:
            bucket["delay_weighted_sum"] += float(r.avg_delay) * delayed_row_cnt
            bucket["delay_weight_cnt"] += delayed_row_cnt

    by_region = [
        RegionalDelayStat(
            region=region_name,
            total_vessels=b["total"],
            on_time_count=b["on_time"],
            slight_delay_count=b["slight_delay"],
            delayed_count=b["delayed"],
            overdue_count=b["overdue"],
            on_time_pct=round((b["on_time"] / b["total"]) * 100.0, 1) if b["total"] else 0.0,
            avg_delay_hours=(
                round(b["delay_weighted_sum"] / b["delay_weight_cnt"], 1)
                if b["delay_weight_cnt"] > 0
                else None
            ),
            delayed_dwt=round(b["delayed_dwt"], 0),
        )
        for region_name, b in sorted(merged_regions.items(), key=lambda kv: kv[1]["total"], reverse=True)
    ]

    return GlobalScheduleSummaryResponse(
        total_active_vessels=total_active,
        evaluated_vessels=evaluated,
        on_time_count=on_time,
        slight_delay_count=slight_delay,
        delayed_count=delayed,
        overdue_count=overdue,
        arrived_count=arrived,
        for_orders_count=for_orders,
        stale_eta_count=stale_eta,
        unmapped_count=unmapped,
        on_time_pct=on_time_pct,
        delayed_pct=delayed_pct,
        avg_delay_hours=avg_delay,
        delayed_dwt_total=round(delayed_dwt_total, 0),
        by_region=by_region,
    )


@router.get("/ports", response_model=list[PortDelayStat])
async def get_delayed_ports(
    hours: int = Query(24, ge=1, le=168),
    region: Optional[str] = Query(None),
    limit: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Top destination ports ranked by inbound vessels and schedule delays."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    conds = [
        Vessel.last_seen >= cutoff,
        commercial_tanker_filter(Vessel),
        is_latest_record(Vessel),
        VesselSchedule.schedule_status.in_(EVALUATED_STATUSES),
    ]
    if region:
        conds.append(_region_filter_clause(region))

    rows = (
        await db.execute(
            select(
                UnlocodePort.locode,
                UnlocodePort.name,
                UnlocodePort.country_code,
                UnlocodePort.region,
                UnlocodePort.latitude,
                UnlocodePort.longitude,
                func.count().label("inbound"),
                func.count().filter(VesselSchedule.schedule_status == "on_time").label("on_time"),
                func.count().filter(VesselSchedule.schedule_status.in_(DELAYED_STATUSES)).label("delayed"),
                func.avg(
                    case(
                        (
                            and_(
                                VesselSchedule.schedule_status.in_(DELAYED_STATUSES),
                                VesselSchedule.delay_hours > 0,
                            ),
                            VesselSchedule.delay_hours,
                        ),
                        else_=None,
                    )
                ).label("avg_delay"),
                func.sum(func.coalesce(Vessel.dwt, 0.0)).label("total_dwt"),
            )
            .join(Vessel, Vessel.mmsi == VesselSchedule.mmsi)
            .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
            .where(and_(*conds))
            .group_by(
                UnlocodePort.locode,
                UnlocodePort.name,
                UnlocodePort.country_code,
                UnlocodePort.region,
                UnlocodePort.latitude,
                UnlocodePort.longitude,
            )
            .order_by(desc("delayed"), desc("inbound"))
            .limit(limit)
        )
    ).all()

    return [
        PortDelayStat(
            locode=r.locode,
            port_name=r.name,
            country_code=r.country_code,
            region=normalize_region(r.region),
            latitude=r.latitude,
            longitude=r.longitude,
            inbound_vessels=int(r.inbound),
            on_time_count=int(r.on_time),
            delayed_count=int(r.delayed),
            delayed_pct=round((int(r.delayed) / int(r.inbound)) * 100.0, 1) if r.inbound else 0.0,
            avg_delay_hours=round(float(r.avg_delay), 1) if r.avg_delay is not None else None,
            total_dwt=round(float(r.total_dwt or 0.0), 0),
        )
        for r in rows
    ]


@router.get("/vessels", response_model=DelayedVesselListResponse)
async def get_scheduled_vessels(
    hours: int = Query(24, ge=1, le=168),
    status: Optional[str] = Query(
        "delayed,overdue,slight_delay",
        description="Comma-separated schedule statuses (or 'all' for all evaluated)",
    ),
    region: Optional[str] = Query(None),
    locode: Optional[str] = Query(None),
    cargo_status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """Paginated leaderboard of scheduled/delayed vessels sorted by delay severity."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    conds = [Vessel.last_seen >= cutoff, commercial_tanker_filter(Vessel), is_latest_record(Vessel)]

    if status and status.lower() != "all":
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if statuses:
            conds.append(VesselSchedule.schedule_status.in_(statuses))
    else:
        conds.append(VesselSchedule.schedule_status.in_(EVALUATED_STATUSES))

    if region:
        conds.append(_region_filter_clause(region))
    if locode:
        conds.append(VesselSchedule.resolved_locode == locode.upper())
    if cargo_status in ("laden", "ballast"):
        conds.append(Vessel.cargo_status == cargo_status)

    base_q = (
        select(Vessel, VesselSchedule, UnlocodePort)
        .join(VesselSchedule, VesselSchedule.mmsi == Vessel.mmsi)
        .outerjoin(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
        .where(and_(*conds))
    )

    total = (await db.execute(select(func.count()).select_from(base_q.subquery()))).scalar() or 0

    rows = (
        await db.execute(
            base_q.order_by(desc(func.coalesce(VesselSchedule.delay_hours, -9999.0)))
            .limit(limit)
            .offset(offset)
        )
    ).all()

    items = [
        DelayedVesselItem(
            mmsi=v.mmsi,
            name=v.name,
            flag=v.flag,
            dwt=sourced_dwt(v.dwt, v.dwt_source),
            cargo_status=v.cargo_status,
            operational_state=v.operational_state,
            last_lat=v.last_lat,
            last_lon=v.last_lon,
            last_speed=v.last_speed,
            raw_destination=sched.raw_destination or v.destination,
            resolved_locode=sched.resolved_locode,
            resolved_destination_name=port.name if port else None,
            resolved_region=normalize_region(port.region) if port else None,
            schedule_status=sched.schedule_status,
            reported_eta=sched.reported_eta,
            original_eta=sched.original_eta,
            calculated_eta=sched.calculated_eta,
            remaining_distance_nm=sched.remaining_distance_nm,
            delay_hours=sched.delay_hours,
            eta_slippage_hours=sched.eta_slippage_hours,
        )
        for v, sched, port in rows
    ]

    return DelayedVesselListResponse(vessels=items, total=total)
