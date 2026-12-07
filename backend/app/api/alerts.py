"""Alerts API endpoints — dark fleet, STS events, chokepoint status."""

from typing import Optional
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func, and_, desc, or_, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import AISGap, STSEvent, Chokepoint, ChokepointTransit, Vessel
from app.schemas import (
    AISGapResponse, STSEventResponse,
    ChokepointResponse, ChokepointTransitResponse,
)

router = APIRouter()


# ─── Dark Fleet ─────────────────────────────────────────────────────────────────

@router.get("/dark-fleet", response_model=list[AISGapResponse])
async def list_dark_fleet(
    status: Optional[str] = Query(None, description="monitoring, dark, extended_dark, resolved"),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """List vessels currently dark or with recent AIS gaps (prioritizing dark/extended_dark)."""
    query = select(AISGap, Vessel.name.label("vessel_name")).outerjoin(
        Vessel, Vessel.mmsi == AISGap.mmsi
    )

    if status:
        status_list = [s.strip() for s in status.split(",") if s.strip()]
        if len(status_list) > 1:
            query = query.where(AISGap.status.in_(status_list))
        elif status_list:
            query = query.where(AISGap.status == status_list[0])
    else:
        query = query.where(AISGap.status != "resolved")

    severity_rank = case(
        (AISGap.status == "extended_dark", 0),
        (AISGap.status == "dark", 1),
        (AISGap.status == "monitoring", 2),
        else_=3,
    )
    query = query.order_by(severity_rank, desc(AISGap.gap_start)).limit(limit)
    result = await db.execute(query)
    rows = result.all()
    items: list[AISGapResponse] = []
    for gap, vname in rows:
        item = AISGapResponse.model_validate(gap)
        item.vessel_name = vname
        items.append(item)
    return items


@router.get("/dark-fleet/{mmsi}/history", response_model=list[AISGapResponse])
async def get_dark_fleet_history(
    mmsi: int,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Get AIS gap history for a specific vessel."""
    query = (
        select(AISGap)
        .where(AISGap.mmsi == mmsi)
        .order_by(desc(AISGap.gap_start))
        .limit(limit)
    )
    result = await db.execute(query)
    gaps = result.scalars().all()
    return [AISGapResponse.model_validate(g) for g in gaps]


# ─── STS Events ────────────────────────────────────────────────────────────────

@router.get("/sts-events", response_model=list[STSEventResponse])
async def list_sts_events(
    status: Optional[str] = Query(None, description="detected, ongoing, confirmed, dismissed"),
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(50, ge=1, le=200),
    deduplicate: bool = Query(True, description="Collapse repeated encounters between the same vessel pair within 24h"),
    db: AsyncSession = Depends(get_db),
):
    """List recent ship-to-ship transfer events (commercial tankers offshore only)."""
    from sqlalchemy.orm import aliased

    from app.models import Port
    from app.services.hormuz_now_ingestion import is_self_sts_pair
    from app.services.sts_detector import is_in_or_near_port
    from app.utils.port_zones import commercial_tanker_filter, parse_geojson_zone
    from app.utils.sts_spoofing import find_spoofing_sink_sts_event_ids

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    va = aliased(Vessel)
    vb = aliased(Vessel)
    query = (
        select(STSEvent)
        .outerjoin(va, va.mmsi == STSEvent.vessel_a_mmsi)
        .outerjoin(vb, vb.mmsi == STSEvent.vessel_b_mmsi)
        .where(
            STSEvent.start_time > cutoff,
            commercial_tanker_filter(va),
            commercial_tanker_filter(vb),
        )
    )

    # Fetch unfiltered by status with a generous floor so spoofing-sink bursts cannot
    # starve small dashboard limits or split mixed detected/confirmed clusters across queries.
    fetch_limit = max(limit * 8 if deduplicate else limit * 4, 500)
    query = query.order_by(desc(STSEvent.start_time)).limit(fetch_limit)
    result = await db.execute(query)
    events = result.scalars().all()

    # Load oil ports + berth/anchorage polygons once to filter out historical in-port false positives
    port_rows = (
        await db.execute(
            select(
                Port.latitude,
                Port.longitude,
                func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
                func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
            )
        )
    ).all()
    oil_ports = [
        (r.latitude, r.longitude)
        for r in port_rows
        if r.latitude is not None and r.longitude is not None
    ]
    port_zones = [
        (
            parse_geojson_zone(r.berth_geojson) if r.berth_geojson else None,
            parse_geojson_zone(r.anchorage_geojson) if r.anchorage_geojson else None,
        )
        for r in port_rows
        if r.berth_geojson or r.anchorage_geojson
    ]

    # Step 1: Remove in-port false positives and normalize port distances.
    offshore_events: list[STSEventResponse] = []
    for e in events:
        true_dist: Optional[float] = None
        if e.lat is not None and e.lon is not None:
            near_port, min_dist = is_in_or_near_port(
                e.lat,
                e.lon,
                oil_ports=oil_ports,
                port_zones=port_zones,
            )
            if near_port:
                continue
            if min_dist < float("inf"):
                true_dist = round(min_dist, 2)

        resp = STSEventResponse.model_validate(e)
        if true_dist is not None and (
            resp.distance_from_port_km is None or true_dist < resp.distance_from_port_km
        ):
            resp.distance_from_port_km = true_dist
        offshore_events.append(resp)

    # Step 2: Enrich vessel metadata and remove self-STS duplicate pairs BEFORE spoofing classification
    # so duplicate MMSIs on one physical hull are collapsed rather than counted as extra vessels.
    meta_map: dict[int, object] = {}
    if offshore_events:
        mmsis = {
            mmsi
            for item in offshore_events
            for mmsi in (item.vessel_a_mmsi, item.vessel_b_mmsi)
            if mmsi
        }
        if mmsis:
            try:
                vessel_rows = (
                    await db.execute(
                        select(Vessel.mmsi, Vessel.name, Vessel.imo, Vessel.length, Vessel.dwt, Vessel.flag).where(
                            Vessel.mmsi.in_(mmsis)
                        )
                    )
                ).all()
                meta_map = {
                    int(r.mmsi): r for r in vessel_rows if hasattr(r, "mmsi")
                }
                cleaned_events: list[STSEventResponse] = []
                for item in offshore_events:
                    va_meta = meta_map.get(item.vessel_a_mmsi)
                    vb_meta = meta_map.get(item.vessel_b_mmsi)
                    if va_meta is not None:
                        item.vessel_a_name = va_meta.name
                    if vb_meta is not None:
                        item.vessel_b_name = vb_meta.name
                    if is_self_sts_pair(
                        item.vessel_a_mmsi,
                        item.vessel_b_mmsi,
                        imo_a=getattr(va_meta, "imo", None),
                        imo_b=getattr(vb_meta, "imo", None),
                        name_a=item.vessel_a_name,
                        name_b=item.vessel_b_name,
                        length_a=getattr(va_meta, "length", None),
                        length_b=getattr(vb_meta, "length", None),
                        dwt_a=getattr(va_meta, "dwt", None),
                        dwt_b=getattr(vb_meta, "dwt", None),
                        flag_a=getattr(va_meta, "flag", None),
                        flag_b=getattr(vb_meta, "flag", None),
                    ):
                        continue
                    cleaned_events.append(item)
                offshore_events = cleaned_events
            except Exception:
                pass

    # Step 3: Filter GNSS spoofing-sink bursts before status filtering and pair deduplication.
    if len(offshore_events) >= 2:
        spoofing_ids = find_spoofing_sink_sts_event_ids(
            offshore_events,
            vessels_by_mmsi=meta_map or None,
        )
        if spoofing_ids:
            offshore_events = [item for item in offshore_events if item.id not in spoofing_ids]

    # Step 4: Apply requested status filter and 24h pair deduplication, then slice to limit.
    allowed_statuses = {s.strip() for s in status.split(",") if s.strip()} if status else None
    filtered_events: list[STSEventResponse] = []
    seen_pairs: dict[frozenset[int], datetime] = {}
    for item in offshore_events:
        if allowed_statuses is not None and item.status not in allowed_statuses:
            continue
        if deduplicate:
            pair = frozenset((item.vessel_a_mmsi, item.vessel_b_mmsi))
            prev_time = seen_pairs.get(pair)
            if prev_time and abs((prev_time - item.start_time).total_seconds()) < 86400:
                continue
            seen_pairs[pair] = item.start_time
        filtered_events.append(item)
        if len(filtered_events) >= limit:
            break

    return filtered_events


@router.get("/sts-events/{event_id}", response_model=STSEventResponse)
async def get_sts_event(event_id: str, db: AsyncSession = Depends(get_db)):
    """Get detail of a specific STS encounter."""
    result = await db.execute(select(STSEvent).where(STSEvent.id == event_id))
    event = result.scalar_one_or_none()
    if not event:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="STS event not found")
    return STSEventResponse.model_validate(event)


# ─── Chokepoints ────────────────────────────────────────────────────────────────

async def get_chokepoint_statuses(db: AsyncSession) -> list[ChokepointResponse]:
    """Compute live congestion status for all chokepoints using currently active transits."""
    from app.services.chokepoint_monitor import (
        ACTIVE_TRANSIT_MAX_HOURS,
        ACTIVE_TRANSIT_SILENCE_HOURS,
    )

    chokepoints_q = select(Chokepoint)
    result = await db.execute(chokepoints_q)
    chokepoints = result.scalars().all()

    now = datetime.now(timezone.utc)
    max_age_cutoff = now - timedelta(hours=ACTIVE_TRANSIT_MAX_HOURS)
    silence_cutoff = now - timedelta(hours=ACTIVE_TRANSIT_SILENCE_HOURS)

    counts_q = (
        select(
            ChokepointTransit.chokepoint_id,
            func.count(func.distinct(ChokepointTransit.mmsi)).label("active_count"),
        )
        .join(Vessel, Vessel.mmsi == ChokepointTransit.mmsi)
        .where(
            and_(
                ChokepointTransit.exit_time.is_(None),
                ChokepointTransit.entry_time >= max_age_cutoff,
                Vessel.last_seen >= silence_cutoff,
            )
        )
        .group_by(ChokepointTransit.chokepoint_id)
    )
    active_counts = {
        row.chokepoint_id: int(row.active_count or 0)
        for row in (await db.execute(counts_q)).all()
    }

    response = []
    for cp in chokepoints:
        current_count = active_counts.get(cp.id, 0)

        threshold = cp.congestion_threshold or 20
        if current_count > threshold * 1.5:
            congestion = "congested"
        elif current_count < threshold * 0.5:
            congestion = "low"
        else:
            congestion = "normal"

        cp_response = ChokepointResponse(
            id=cp.id,
            name=cp.name,
            region=cp.region,
            avg_daily_oil_flow_mbd=cp.avg_daily_oil_flow_mbd,
            congestion_threshold=cp.congestion_threshold,
            current_vessel_count=current_count,
            congestion_status=congestion,
        )
        response.append(cp_response)

    return response


@router.get("/chokepoints", response_model=list[ChokepointResponse])
async def list_chokepoints(db: AsyncSession = Depends(get_db)):
    """Get current status of all chokepoints with live vessel counts."""
    return await get_chokepoint_statuses(db)


@router.get("/chokepoints/{cp_id}/transits", response_model=list[ChokepointTransitResponse])
async def get_chokepoint_transits(
    cp_id: int,
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Get recent transits through a chokepoint."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    query = (
        select(ChokepointTransit)
        .where(and_(
            ChokepointTransit.chokepoint_id == cp_id,
            ChokepointTransit.entry_time > cutoff,
        ))
        .order_by(desc(ChokepointTransit.entry_time))
        .limit(limit)
    )
    result = await db.execute(query)
    transits = result.scalars().all()
    return [ChokepointTransitResponse.model_validate(t) for t in transits]


@router.get("/chokepoints/{cp_id}/stats")
async def get_chokepoint_stats(
    cp_id: int,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get historical transit stats for a chokepoint."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    # Daily transit counts
    from sqlalchemy import cast, Date
    daily_q = (
        select(
            func.date_trunc("day", ChokepointTransit.entry_time).label("date"),
            func.count().label("transit_count"),
            func.avg(ChokepointTransit.transit_duration_min).label("avg_duration_min"),
        )
        .where(and_(
            ChokepointTransit.chokepoint_id == cp_id,
            ChokepointTransit.entry_time > cutoff,
        ))
        .group_by("date")
        .order_by("date")
    )
    result = await db.execute(daily_q)
    rows = result.all()

    return {
        "chokepoint_id": cp_id,
        "period_days": days,
        "daily_stats": [
            {
                "date": str(row.date.date()) if row.date else None,
                "transit_count": row.transit_count,
                "avg_duration_min": round(row.avg_duration_min, 1) if row.avg_duration_min else None,
            }
            for row in rows
        ],
    }
