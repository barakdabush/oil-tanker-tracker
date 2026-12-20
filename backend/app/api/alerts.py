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
    GNSSSpoofingOverviewResponse,
)
from app.services.gnss_spoofing_detector import build_spoofing_overview

router = APIRouter()


# ─── GNSS Spoofing / Electronic Warfare ────────────────────────────────────────

@router.get("/spoofing-events", response_model=GNSSSpoofingOverviewResponse)
async def list_spoofing_events(
    hours: int = Query(168, ge=1, le=720, description="Lookback window in hours (default 168h / 7 days)"),
    status: Optional[str] = Query(None, description="Optional filter: active or ended"),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List regional GNSS spoofing / EW interference events and fleet impact KPIs."""
    return await build_spoofing_overview(db, hours=hours, status=status, limit=limit)


# ─── Dark Fleet ─────────────────────────────────────────────────────────────────

@router.get("/dark-fleet", response_model=list[AISGapResponse])
async def list_dark_fleet(
    status: Optional[str] = Query(
        None, description="monitoring, dark, extended_dark, out_of_coverage, resolved"
    ),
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
        # Default list is the dark fleet: silences we would have heard, not ships out of range.
        query = query.where(AISGap.status.notin_(["resolved", "out_of_coverage"]))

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

    from app.config import settings
    from app.models import Port
    from app.services.hormuz_now_ingestion import is_self_sts_pair
    from app.services.sts_detector import is_in_or_near_port
    from app.utils.port_zones import commercial_tanker_filter, parse_geojson_zone
    from app.utils.sts_spoofing import (
        compute_bbox_deltas,
        find_spoofing_sink_sts_event_ids,
        lon_bbox_ranges,
    )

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

    allowed_statuses = [s.strip() for s in status.split(",") if s.strip()] if status else None
    if allowed_statuses:
        if len(allowed_statuses) > 1:
            query = query.where(STSEvent.status.in_(allowed_statuses))
        else:
            query = query.where(STSEvent.status == allowed_statuses[0])

    # Keep a generous floor so spoofing bursts cannot starve small dashboard limits,
    # while preserving SQL status filtering so ?status=confirmed never starves behind
    # hundreds of newer detected rows.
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

    # When filtering by a narrow status subset (e.g. ?status=confirmed), load nearby commercial
    # sibling events of any non-dismissed status within the spoofing window so a mixed
    # confirmed+detected burst is still caught. Skip when allowed_statuses already covers all
    # active non-dismissed statuses (e.g. MapView's ?status=detected,ongoing,confirmed).
    _ACTIVE_STS_STATUSES = {"detected", "ongoing", "confirmed"}
    sibling_context: list[STSEvent] = []
    needs_sibling_context = bool(
        allowed_statuses
        and offshore_events
        and not _ACTIVE_STS_STATUSES.issubset(set(allowed_statuses))
    )
    if needs_sibling_context:
        window_delta = timedelta(hours=settings.STS_SPOOFING_SINK_WINDOW_HOURS)
        overlap_pad_delta = timedelta(seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S)
        max_sink_radius_m = max(
            settings.STS_SPOOFING_SINK_RADIUS_M,
            settings.STS_SPOOFING_SINK_TIGHT_RADIUS_M,
        )
        fetched_ids = {item.id for item in offshore_events}
        # Merge items sharing a coarse (~200 m, 1 h) bucket into a single bounding envelope
        # so SQL OR fanout stays compact with ZERO spatial or temporal under-coverage.
        bucket_envelopes: dict[tuple[int, int, int], list] = {}
        for item in offshore_events:
            if item.lat is None or item.lon is None or item.start_time is None:
                continue
            item_end = item.end_time or item.start_time
            bucket_key = (
                round(item.lat * 500),
                round(item.lon * 500),
                int(item.start_time.timestamp() // 3600),
            )
            env = bucket_envelopes.get(bucket_key)
            if env is None:
                bucket_envelopes[bucket_key] = [
                    item.lat, item.lat, item.lon, item.lon, item.start_time, item_end
                ]
            else:
                env[0] = min(env[0], item.lat)
                env[1] = max(env[1], item.lat)
                env[2] = min(env[2], item.lon)
                env[3] = max(env[3], item.lon)
                env[4] = min(env[4], item.start_time)
                env[5] = max(env[5], item_end)

        sibling_filters = []
        for min_lat, max_lat, min_lon, max_lon, min_start, max_end in bucket_envelopes.values():
            lat_d, lon_d = compute_bbox_deltas(max(abs(min_lat), abs(max_lat)), max_sink_radius_m)
            lon_ranges = (
                lon_bbox_ranges(min_lon, lon_d)
                if min_lon == max_lon
                else lon_bbox_ranges((min_lon + max_lon) / 2.0, ((max_lon - min_lon) / 2.0) + lon_d)
            )
            lon_clause = or_(*(STSEvent.lon.between(lo, hi) for lo, hi in lon_ranges))
            sibling_filters.append(
                and_(
                    STSEvent.lat.between(min_lat - lat_d, max_lat + lat_d),
                    lon_clause,
                    or_(
                        STSEvent.start_time.between(
                            min_start - window_delta,
                            max_end + window_delta,
                        ),
                        and_(
                            STSEvent.end_time >= min_start - overlap_pad_delta,
                            STSEvent.start_time <= max_end + overlap_pad_delta,
                        ),
                    ),
                )
            )
        if sibling_filters:
            sib_va = aliased(Vessel)
            sib_vb = aliased(Vessel)
            sibling_rows = (
                await db.execute(
                    select(STSEvent)
                    .outerjoin(sib_va, sib_va.mmsi == STSEvent.vessel_a_mmsi)
                    .outerjoin(sib_vb, sib_vb.mmsi == STSEvent.vessel_b_mmsi)
                    .where(
                        STSEvent.id.notin_(fetched_ids),
                        STSEvent.status != "dismissed",
                        commercial_tanker_filter(sib_va),
                        commercial_tanker_filter(sib_vb),
                        or_(*sibling_filters),
                    )
                )
            ).scalars().all()
            sibling_context = [row for row in sibling_rows if row.id not in fetched_ids]

    # Step 2: Enrich vessel metadata and remove self-STS duplicate pairs BEFORE spoofing classification
    # so duplicate MMSIs on one physical hull are collapsed rather than counted as extra vessels.
    meta_map: dict[int, object] = {}
    if offshore_events:
        mmsis = {
            mmsi
            for item in (*offshore_events, *sibling_context)
            for mmsi in (item.vessel_a_mmsi, item.vessel_b_mmsi)
            if mmsi
        }
        if mmsis:
            try:
                from app.services.hormuz_now_ingestion import is_synthetic_mmsi

                vessel_rows = (
                    await db.execute(
                        select(
                            Vessel.mmsi,
                            Vessel.name,
                            Vessel.imo,
                            Vessel.length,
                            Vessel.dwt,
                            Vessel.flag,
                            Vessel.last_lat,
                            Vessel.last_lon,
                        ).where(Vessel.mmsi.in_(mmsis))
                    )
                ).all()
                meta_map = {
                    int(r.mmsi): r for r in vessel_rows if hasattr(r, "mmsi")
                }

                def _is_retired_synthetic(meta: object) -> bool:
                    return (
                        meta is not None
                        and is_synthetic_mmsi(int(meta.mmsi))
                        and hasattr(meta, "last_lat")
                        and meta.last_lat is None
                        and getattr(meta, "last_lon", None) is None
                    )

                def _is_self(evt_obj: object, name_a: Optional[str] = None, name_b: Optional[str] = None) -> bool:
                    va_meta = meta_map.get(evt_obj.vessel_a_mmsi)
                    vb_meta = meta_map.get(evt_obj.vessel_b_mmsi)
                    return is_self_sts_pair(
                        evt_obj.vessel_a_mmsi,
                        evt_obj.vessel_b_mmsi,
                        imo_a=getattr(va_meta, "imo", None),
                        imo_b=getattr(vb_meta, "imo", None),
                        name_a=name_a if name_a is not None else getattr(va_meta, "name", None),
                        name_b=name_b if name_b is not None else getattr(vb_meta, "name", None),
                        length_a=getattr(va_meta, "length", None),
                        length_b=getattr(vb_meta, "length", None),
                        dwt_a=getattr(va_meta, "dwt", None),
                        dwt_b=getattr(vb_meta, "dwt", None),
                        flag_a=getattr(va_meta, "flag", None),
                        flag_b=getattr(vb_meta, "flag", None),
                    )

                cleaned_events: list[STSEventResponse] = []
                for item in offshore_events:
                    va_meta = meta_map.get(item.vessel_a_mmsi)
                    vb_meta = meta_map.get(item.vessel_b_mmsi)
                    if _is_retired_synthetic(va_meta) or _is_retired_synthetic(vb_meta):
                        continue
                    if va_meta is not None:
                        item.vessel_a_name = va_meta.name
                    if vb_meta is not None:
                        item.vessel_b_name = vb_meta.name
                    if _is_self(item, item.vessel_a_name, item.vessel_b_name):
                        continue
                    cleaned_events.append(item)
                offshore_events = cleaned_events
                if sibling_context:
                    sibling_context = [
                        row
                        for row in sibling_context
                        if not _is_self(row)
                        and not _is_retired_synthetic(meta_map.get(row.vessel_a_mmsi))
                        and not _is_retired_synthetic(meta_map.get(row.vessel_b_mmsi))
                    ]
            except Exception:
                pass

    # Step 3: Filter GNSS spoofing-sink bursts before pair deduplication.
    spoof_inputs = [*offshore_events, *sibling_context]
    if len(spoof_inputs) >= 2:
        spoofing_ids = find_spoofing_sink_sts_event_ids(
            spoof_inputs,
            vessels_by_mmsi=meta_map or None,
        )
        if spoofing_ids:
            offshore_events = [item for item in offshore_events if item.id not in spoofing_ids]

    # Step 4: Apply 24h pair deduplication and slice to limit.
    filtered_events: list[STSEventResponse] = []
    seen_pairs: dict[frozenset[int], datetime] = {}
    for item in offshore_events:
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
