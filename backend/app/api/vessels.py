"""Vessel API endpoints."""

import asyncio
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, and_, desc, or_, String
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    Vessel,
    VesselPosition,
    CargoEvent,
    OfacSanctionedVessel,
    Port,
    Chokepoint,
    ChokepointTransit,
    UnlocodePort,
    VesselSchedule,
    AISGap,
)
from app.schemas import (
    EstimatedRoutesRequest,
    EstimatedRoutesResponse,
    JoinedMmsi,
    VesselResponse,
    VesselListResponse,
    PositionResponse,
    TrailResponse,
    VesselReplayResponse,
    CargoEventResponse,
    VesselScheduleDetailResponse,
)
from app.schemas.journey import VesselJourneyResponse
from app.services.journey_analysis import build_journey
from app.services.destination_resolver import get_destination_resolver
from app.services.estimated_route import estimate_routes
from app.services.hull_identity import load_hull
from app.services.position_cleanup import cleanup_corrupted_positions
from app.services.vessel_dedup_audit import (
    cleanup_duplicate_vessels,
    verify_vessel_uniqueness,
)
from app.services.vessel_search import find_past_identities
from app.services.vessel_replay import (
    DEFAULT_MAX_VESSELS,
    HARD_MAX_VESSELS,
    MAX_REPLAY_HOURS,
    MIN_REPLAY_HOURS,
    fetch_area_vessel_replay,
)
from app.services.cargo_inference import HORMUZ_NAME, infer_cargo_from_hormuz_transit
from app.services.eta_quality import effective_eta
from app.services.schedule_evaluator import evaluate_vessel_schedule
from app.utils.cargo import CargoWeight, estimate_cargo_weight, sourced_dwt
from app.utils.gas_carriers import gas_carrier_reason
from app.utils.geo import MAX_PLAUSIBLE_TANKER_SPEED_KNOTS, _ensure_utc, despike_positions
from app.utils.port_zones import commercial_tanker_filter

router = APIRouter()


async def _get_sanction_maps(db: AsyncSession, vessels: list[Vessel]) -> tuple[dict[int, str], dict[int, str]]:
    """Return ({imo: program}, {mmsi: program}) maps for a batch of vessels."""
    imos = [v.imo for v in vessels if v.imo]
    mmsis = [v.mmsi for v in vessels if v.mmsi]
    if not imos and not mmsis:
        return {}, {}

    conds = []
    if imos:
        conds.append(OfacSanctionedVessel.imo.in_(imos))
    if mmsis:
        conds.append(OfacSanctionedVessel.mmsi.in_(mmsis))

    rows = (await db.execute(
        select(OfacSanctionedVessel.imo, OfacSanctionedVessel.mmsi, OfacSanctionedVessel.program)
        .where(or_(*conds))
    )).all()

    by_imo: dict[int, str] = {}
    by_mmsi: dict[int, str] = {}
    for imo, mmsi, program in rows:
        prog = program or "OFAC SDN"
        if imo:
            by_imo[imo] = prog
        if mmsi:
            by_mmsi[mmsi] = prog
    return by_imo, by_mmsi


async def _get_schedule_summary_map(db: AsyncSession, vessels: list[Vessel]) -> dict[int, dict]:
    """Return lightweight {mmsi: summary_dict} map (excluding route_geojson) for a batch of vessels."""
    mmsis = [v.mmsi for v in vessels if v.mmsi]
    if not mmsis:
        return {}

    rows = (
        await db.execute(
            select(
                VesselSchedule.mmsi,
                VesselSchedule.resolved_locode,
                UnlocodePort.name.label("dest_name"),
                VesselSchedule.schedule_status,
                VesselSchedule.delay_hours,
                VesselSchedule.calculated_eta,
                VesselSchedule.remaining_distance_nm,
            )
            .outerjoin(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
            .where(VesselSchedule.mmsi.in_(mmsis))
        )
    ).all()

    return {
        row.mmsi: {
            "resolved_locode": row.resolved_locode,
            "resolved_destination_name": row.dest_name,
            "schedule_status": row.schedule_status,
            "delay_hours": row.delay_hours,
            "calculated_eta": row.calculated_eta,
            "remaining_distance_nm": row.remaining_distance_nm,
        }
        for row in rows
    }


async def _get_cargo_inference_map(db: AsyncSession, vessels: list[Vessel]) -> dict[int, tuple[str, str]]:
    """Infer cargo for vessels with unknown cargo from their latest Hormuz transit direction."""
    mmsis = [
        v.mmsi for v in vessels
        if v.mmsi and (v.cargo_status in (None, "unknown"))
    ]
    if not mmsis:
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    rows = (
        await db.execute(
            select(ChokepointTransit.mmsi, ChokepointTransit.direction, ChokepointTransit.entry_time)
            .join(Chokepoint, Chokepoint.id == ChokepointTransit.chokepoint_id)
            .where(
                Chokepoint.name == HORMUZ_NAME,
                ChokepointTransit.mmsi.in_(mmsis),
                ChokepointTransit.entry_time >= cutoff,
            )
            .order_by(ChokepointTransit.mmsi, desc(ChokepointTransit.entry_time))
        )
    ).all()
    out: dict[int, tuple[str, str]] = {}
    for mmsi, direction, entry_time in rows:
        if mmsi in out:
            continue
        inferred = infer_cargo_from_hormuz_transit(direction, entry_time)
        if inferred:
            out[mmsi] = inferred
    return out


async def _get_port_name_map(db: AsyncSession, vessels: list[Vessel]) -> dict[int, str]:
    """Return {port_id: port_name} map for vessels currently associated with a port."""
    port_ids = list({v.current_port_id for v in vessels if v.current_port_id is not None})
    if not port_ids:
        return {}
    rows = (
        await db.execute(select(Port.id, Port.name).where(Port.id.in_(port_ids)))
    ).all()
    return {r.id: r.name for r in rows}


def _cargo_weight(v: Vessel) -> Optional[CargoWeight]:
    return estimate_cargo_weight(
        v.draft,
        cargo_status=v.cargo_status,
        min_draft=v.min_draft,
        max_draft=v.max_draft,
        length_m=v.length,
        beam_m=v.beam,
        dwt=v.dwt,
        dwt_source=v.dwt_source,
        is_gas_carrier=bool(v.is_gas_carrier)
        or gas_carrier_reason(v.name, v.length, v.beam, v.max_draft) is not None,
    )


def _to_vessel_response(
    v: Vessel,
    by_imo: dict[int, str],
    by_mmsi: dict[int, str],
    sched_map: Optional[dict[int, dict]] = None,
    port_name_map: Optional[dict[int, str]] = None,
    cargo_inference_map: Optional[dict[int, tuple[str, str]]] = None,
) -> VesselResponse:
    resp = VesselResponse.model_validate(v)
    resp.dwt = sourced_dwt(v.dwt, v.dwt_source)
    program = (by_imo.get(v.imo) if v.imo else None) or by_mmsi.get(v.mmsi)
    if program:
        resp.is_sanctioned = True
        resp.sanctions_program = program
    if port_name_map and v.current_port_id is not None:
        resp.current_port_name = port_name_map.get(v.current_port_id)
    if sched_map and v.mmsi in sched_map:
        s = sched_map[v.mmsi]
        resp.resolved_locode = s["resolved_locode"]
        resp.resolved_destination_name = s["resolved_destination_name"]
        resp.schedule_status = s["schedule_status"]
        resp.delay_hours = s["delay_hours"]
        resp.calculated_eta = s["calculated_eta"]
        resp.remaining_distance_nm = s["remaining_distance_nm"]
    weight = _cargo_weight(v)
    if weight is not None:
        resp.cargo_tonnes, resp.cargo_fill = weight.tonnes, weight.fill_fraction
        resp.cargo_tonnes_low, resp.cargo_tonnes_high = weight.low, weight.high
    if cargo_inference_map and v.mmsi in cargo_inference_map:
        resp.cargo_inferred, resp.cargo_inference_basis = cargo_inference_map[v.mmsi]
    resp.effective_eta, resp.eta_source, resp.eta_is_stale = effective_eta(
        resp.eta, resp.calculated_eta, resp.schedule_status
    )
    return resp


async def serialize_vessels(db: AsyncSession, vessels: list[Vessel]) -> list[VesselResponse]:
    """Vessel responses with sanctions, schedule, port name and inferred cargo attached."""
    by_imo, by_mmsi = await _get_sanction_maps(db, vessels)
    sched_map = await _get_schedule_summary_map(db, vessels)
    port_name_map = await _get_port_name_map(db, vessels)
    cargo_inf_map = await _get_cargo_inference_map(db, vessels)
    return [_to_vessel_response(v, by_imo, by_mmsi, sched_map, port_name_map, cargo_inf_map) for v in vessels]


def _resolve_seen_within_hours(
    seen_within_hours: Optional[float],
    search: Optional[str],
    status: Optional[str],
) -> float:
    """Resolve effective recency window: explicit value wins, otherwise skip 6h cutoff on search or dark filter."""
    if seen_within_hours is not None:
        return seen_within_hours
    if (search and search.strip()) or status in ("dark", "out_of_range"):
        return 0.0
    return 6.0


@router.get("", response_model=VesselListResponse)
async def list_vessels(
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None, description="Filter: in_transit, at_port, dark, out_of_range"),
    schedule_status: Optional[str] = Query(None, description="Comma-separated schedule statuses (e.g. delayed,overdue)"),
    seen_within_hours: Optional[float] = Query(
        None,
        ge=0,
        description="Only show vessels seen within this many hours. Defaults to 6h for map browsing, 0 (no cutoff) for search or dark status.",
    ),
    lat_min: Optional[float] = Query(None, description="Viewport south bound"),
    lon_min: Optional[float] = Query(None, description="Viewport west bound"),
    lat_max: Optional[float] = Query(None, description="Viewport north bound"),
    lon_max: Optional[float] = Query(None, description="Viewport east bound"),
    db: AsyncSession = Depends(get_db),
):
    """List tracked tankers with latest positions. Supports spatial bbox filtering."""
    query = select(Vessel).where(
        Vessel.last_lat.isnot(None),
        Vessel.last_lon.isnot(None),
        commercial_tanker_filter(Vessel),
    )

    search_term = search.strip() if search else None

    # Filter by recency (default: last 6 hours for browsing; no cutoff when searching or filtering dark vessels)
    effective_seen_hours = _resolve_seen_within_hours(seen_within_hours, search_term, status)
    if effective_seen_hours > 0:
        recency_cutoff = datetime.now(timezone.utc) - timedelta(hours=effective_seen_hours)
        query = query.where(Vessel.last_seen >= recency_cutoff)

    past_identities: dict[int, str] = {}
    if search_term:
        past_identities = await find_past_identities(db, search_term)
        query = query.where(
            Vessel.name.ilike(f"%{search_term}%")
            | Vessel.mmsi.cast(String).contains(search_term)
            | Vessel.mmsi.in_(past_identities)
        )

    if lat_min is not None and lon_min is not None and lat_max is not None and lon_max is not None:
        query = query.where(
            Vessel.last_lat.between(lat_min, lat_max),
            Vessel.last_lon.between(lon_min, lon_max),
        )

    if status == "in_transit":
        query = query.where(Vessel.last_speed > 3)
    elif status == "at_port":
        query = query.where(Vessel.last_speed <= 1)
    elif status in ("dark", "out_of_range"):
        # dark: silent where we would have heard it; out_of_range: silent outside AIS coverage.
        gap_statuses = ["dark", "extended_dark"] if status == "dark" else ["out_of_coverage"]
        query = query.where(
            select(AISGap.id)
            .where(
                AISGap.mmsi == Vessel.mmsi,
                AISGap.gap_end.is_(None),
                AISGap.status.in_(gap_statuses),
            )
            .exists()
        )

    if schedule_status:
        statuses = [s.strip() for s in schedule_status.split(",") if s.strip()]
        if statuses:
            query = query.join(VesselSchedule, VesselSchedule.mmsi == Vessel.mmsi).where(
                VesselSchedule.schedule_status.in_(statuses)
            )

    # Count total
    count_q = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_q)).scalar() or 0

    # Fetch page
    query = query.order_by(desc(Vessel.last_seen)).limit(limit).offset(offset)
    result = await db.execute(query)
    vessels = list(result.scalars().all())
    also_seen_as = {
        v.mmsi: past_identities[v.mmsi]
        for v in vessels
        if v.mmsi in past_identities
        and search_term.lower() not in (v.name or "").lower()
        and search_term not in str(v.mmsi)
    }
    return VesselListResponse(
        vessels=await serialize_vessels(db, vessels), total=total, also_seen_as=also_seen_as
    )


@router.post("/estimated-routes", response_model=EstimatedRoutesResponse)
async def get_estimated_routes(request: EstimatedRoutesRequest):
    """Likely sea routes across silences in a trail. Guesses for drawing, never recorded positions."""
    return EstimatedRoutesResponse(routes=await asyncio.to_thread(estimate_routes, request.legs))


@router.post("/cleanup-positions")
async def cleanup_positions(
    mmsi: Optional[int] = Query(None, description="Optional MMSI to clean; omit to scan all vessels"),
    dry_run: bool = Query(False, description="If true, report corrupted rows without modifying the DB"),
    max_speed_knots: float = Query(MAX_PLAUSIBLE_TANKER_SPEED_KNOTS, gt=0, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Retroactively delete corrupted/spoofed vessel_positions spikes and repair vessels.last_lat/last_lon."""
    return await cleanup_corrupted_positions(
        db,
        mmsi=mmsi,
        dry_run=dry_run,
        max_speed_knots=max_speed_knots,
    )


@router.get("/verify-uniqueness")
async def verify_vessel_uniqueness_endpoint(
    active_within_hours: int = Query(
        24,
        ge=0,
        le=720,
        description="Verify vessels seen within this many hours (0 to scan all positioned commercial tankers)",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Verify database vessel uniqueness invariants and absence of phantom self-STS events."""
    return await verify_vessel_uniqueness(db, active_within_hours=active_within_hours)


@router.post("/cleanup-duplicates")
async def cleanup_duplicates_endpoint(
    dry_run: bool = Query(False, description="If true, report duplicate/hijacked vessels and self-STS events without modifying the DB"),
    active_within_hours: int = Query(
        0,
        ge=0,
        le=720,
        description="Optional recency window in hours (0 scans all positioned commercial vessels)",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Repair hijacked real MMSIs, retire all duplicate vessel classes, and delete phantom self-STS events."""
    return await cleanup_duplicate_vessels(
        db,
        dry_run=dry_run,
        active_within_hours=active_within_hours,
    )


@router.post("/cleanup-synthetic-duplicates")
async def cleanup_synthetic_duplicates_endpoint(
    dry_run: bool = Query(False, description="If true, report duplicate/hijacked vessels and self-STS events without modifying the DB"),
    db: AsyncSession = Depends(get_db),
):
    """Retire duplicate/hijacked vessels (including synthetic 990M+ ghosts) and remove phantom self-STS events."""
    return await cleanup_duplicate_vessels(db, dry_run=dry_run)


@router.get("/replay", response_model=VesselReplayResponse)
async def get_area_vessel_replay(
    lat_min: float = Query(..., ge=-90.0, le=90.0, description="Viewport south bound"),
    lon_min: float = Query(..., description="Viewport west bound"),
    lat_max: float = Query(..., ge=-90.0, le=90.0, description="Viewport north bound"),
    lon_max: float = Query(..., description="Viewport east bound"),
    start_time: datetime = Query(..., description="Replay window start timestamp (ISO 8601 UTC)"),
    hours: float = Query(
        24.0,
        ge=MIN_REPLAY_HOURS,
        le=MAX_REPLAY_HOURS,
        description="Replay duration in hours (1 to 168 / 7 days)",
    ),
    max_vessels: int = Query(
        DEFAULT_MAX_VESSELS,
        ge=1,
        le=HARD_MAX_VESSELS,
        description="Maximum number of vessels to include in the replay payload",
    ),
    hide_spoofed: bool = Query(
        False,
        description="When true, strip fixes belonging to detected GNSS spoofing sinks and impossible speeds (>35 kn)",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return despiked historical vessel movement tracks inside a viewport for fast-forward playback."""
    try:
        return await fetch_area_vessel_replay(
            db,
            lat_min=lat_min,
            lon_min=lon_min,
            lat_max=lat_max,
            lon_max=lon_max,
            start_time=start_time,
            hours=hours,
            max_vessels=max_vessels,
            hide_spoofed=hide_spoofed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/lanes")
async def get_traffic_lanes_grid(
    days: int = Query(14, ge=1, le=60, description="How many days of tracks to stack"),
    cell_deg: float | None = Query(
        None, ge=0.01, le=1.0, description="Grid cell size in degrees (default 0.2, or 0.025 for a tile)"
    ),
    min_vessels: int = Query(3, ge=1, le=1000, description="Hide cells fewer distinct vessels crossed"),
    tile_lat: int | None = Query(None, ge=-90, le=89, description="South edge of a fine-grid tile"),
    tile_lon: int | None = Query(None, ge=-180, le=179, description="West edge of a fine-grid tile"),
    tile_size: int = Query(5, description="Tile size in degrees: 20, 10, 5, 2 or 1"),
    db: AsyncSession = Depends(get_db),
):
    """Most common vessel paths: all vessel tracks summed on a grid.

    Each cell carries the number of distinct vessels whose (moving) track crossed it
    in the window. Without a tile the whole world comes back on a 0.2-degree grid;
    with ``tile_lat``/``tile_lon`` (multiples of ``tile_size``) only that tile, on
    the finer grid that goes with its size, for a zoomed-in map. Cached for an hour
    per parameter set.
    """
    from app.services.traffic_lanes import (
        DETAIL_LEVELS,
        LaneParams,
        get_traffic_lanes,
    )

    if (tile_lat is None) != (tile_lon is None):
        raise HTTPException(status_code=400, detail="tile_lat and tile_lon go together")
    if tile_lat is None:
        cell = 0.2 if cell_deg is None else cell_deg
        if cell < 0.05:
            raise HTTPException(status_code=400, detail="cell_deg below 0.05 needs a tile")
        p = LaneParams(days=days, cell_deg=cell, min_vessels=min_vessels)
    else:
        if tile_size not in DETAIL_LEVELS:
            raise HTTPException(status_code=400, detail=f"tile_size is one of {sorted(DETAIL_LEVELS)}")
        if tile_lat % tile_size or tile_lon % tile_size:
            raise HTTPException(status_code=400, detail=f"tile corners are multiples of {tile_size}")
        finest = DETAIL_LEVELS[tile_size]
        if cell_deg is not None and cell_deg < finest:
            raise HTTPException(status_code=400, detail=f"cell_deg below {finest} needs a smaller tile")
        p = LaneParams(
            days=days,
            cell_deg=finest if cell_deg is None else cell_deg,
            min_vessels=min_vessels,
            tile_lat=tile_lat,
            tile_lon=tile_lon,
            tile_size=tile_size,
        )
    return await get_traffic_lanes(db, p)


@router.get("/{mmsi}", response_model=VesselResponse)
async def get_vessel(mmsi: int, db: AsyncSession = Depends(get_db)):
    """Get vessel detail with latest position."""
    result = await db.execute(select(Vessel).where(Vessel.mmsi == mmsi))
    vessel = result.scalar_one_or_none()
    if not vessel:
        raise HTTPException(status_code=404, detail="Vessel not found")
    return (await serialize_vessels(db, [vessel]))[0]


@router.get("/{mmsi}/journey", response_model=VesselJourneyResponse)
async def get_vessel_journey(
    mmsi: int,
    days: int = Query(14, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
):
    """Stops, sailing legs and ship-to-ship meetings over the last ``days``, built on demand."""
    vessel = (await db.execute(select(Vessel).where(Vessel.mmsi == mmsi))).scalar_one_or_none()
    if not vessel:
        raise HTTPException(status_code=404, detail="Vessel not found")
    return await build_journey(db, vessel, days)


@router.get("/{mmsi}/schedule", response_model=VesselScheduleDetailResponse)
async def get_vessel_schedule(mmsi: int, db: AsyncSession = Depends(get_db)):
    """Return full evaluated schedule and projected sea-route polyline for a vessel.

    Uses the cached ``vessel_schedules`` row when available and falls back to live
    on-the-fly evaluation if the periodic worker has not yet evaluated this vessel.
    """
    vessel = (await db.execute(select(Vessel).where(Vessel.mmsi == mmsi))).scalar_one_or_none()
    if not vessel:
        raise HTTPException(status_code=404, detail="Vessel not found")

    row = (
        await db.execute(
            select(VesselSchedule, UnlocodePort)
            .outerjoin(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
            .where(VesselSchedule.mmsi == mmsi)
        )
    ).first()

    if row is not None:
        sched, port = row
        return VesselScheduleDetailResponse(
            mmsi=vessel.mmsi,
            vessel_name=vessel.name,
            raw_destination=sched.raw_destination or vessel.destination,
            resolved_locode=sched.resolved_locode,
            resolved_destination_name=port.name if port else None,
            resolved_country_code=port.country_code if port else None,
            resolved_region=port.region if port else None,
            destination_lat=port.latitude if port else None,
            destination_lon=port.longitude if port else None,
            match_method=sched.match_method,
            match_confidence=sched.match_confidence,
            reported_eta=sched.reported_eta,
            eta_updated_at=vessel.eta_updated_at,
            original_eta=sched.original_eta,
            calculated_eta=sched.calculated_eta,
            remaining_distance_nm=sched.remaining_distance_nm,
            assumed_speed_knots=sched.assumed_speed_knots,
            delay_hours=sched.delay_hours,
            eta_slippage_hours=sched.eta_slippage_hours,
            schedule_status=sched.schedule_status,
            route_type=sched.route_type,
            route_geojson=sched.route_geojson,
            evaluated_at=sched.evaluated_at,
        )

    # On-the-fly fallback when the vessel hasn't been evaluated by the worker yet.
    # Run in a worker thread so synchronous searoute / dataset loading never blocks uvicorn's event loop.
    now = datetime.now(timezone.utc)

    def _compute_fallback():
        resolver = get_destination_resolver()
        return evaluate_vessel_schedule(vessel=vessel, existing=None, resolver=resolver, now=now)

    ev = await asyncio.to_thread(_compute_fallback)
    port = ev.resolved_port
    return VesselScheduleDetailResponse(
        mmsi=vessel.mmsi,
        vessel_name=vessel.name,
        raw_destination=vessel.destination,
        resolved_locode=ev.resolved_locode,
        resolved_destination_name=port.name if port else None,
        resolved_country_code=port.country_code if port else None,
        resolved_region=port.region if port else None,
        destination_lat=port.latitude if port else None,
        destination_lon=port.longitude if port else None,
        match_method=ev.match_method,
        match_confidence=ev.match_confidence,
        reported_eta=ev.reported_eta,
        eta_updated_at=vessel.eta_updated_at,
        original_eta=ev.original_eta,
        calculated_eta=ev.calculated_eta,
        remaining_distance_nm=ev.remaining_distance_nm,
        assumed_speed_knots=ev.assumed_speed_knots,
        delay_hours=ev.delay_hours,
        eta_slippage_hours=ev.eta_slippage_hours,
        schedule_status=ev.schedule_status,
        route_type=ev.route_type,
        route_geojson=ev.route_geojson,
        evaluated_at=now,
    )


@router.get("/{mmsi}/trail", response_model=TrailResponse)
async def get_vessel_trail(
    mmsi: int,
    hours: int = Query(0, ge=0),
    start_time: Optional[datetime] = Query(None),
    end_time: Optional[datetime] = Query(None),
    max_points: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """Recorded positions of a ship, under every MMSI it used, with time filtering."""
    vessel = (await db.execute(select(Vessel).where(Vessel.mmsi == mmsi))).scalar_one_or_none()
    hull = await load_hull(db, vessel) if vessel else None
    mmsis = hull.mmsis if hull else (mmsi,)
    query = select(
        VesselPosition.time,
        VesselPosition.mmsi,
        VesselPosition.latitude,
        VesselPosition.longitude,
        VesselPosition.speed,
        VesselPosition.course,
        VesselPosition.heading,
        VesselPosition.draft,
        VesselPosition.source,
    ).where(VesselPosition.mmsi.in_(mmsis))

    cutoff: Optional[datetime] = None
    if start_time and end_time:
        query = query.where(VesselPosition.time.between(start_time, end_time))
    elif hours > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        query = query.where(VesselPosition.time > cutoff)

    query = query.order_by(VesselPosition.time.asc())

    result = await db.execute(query)
    rows = list(result.all())

    # Include each record's latest position from vessels table (updated every ~60s vs 30m/10km in vessel_positions)
    records = (
        await db.execute(
            select(
                Vessel.mmsi, Vessel.name, Vessel.last_seen, Vessel.last_lat, Vessel.last_lon,
                Vessel.last_speed, Vessel.last_course, Vessel.draft, Vessel.last_source,
            ).where(Vessel.mmsi.in_(mmsis))
        )
    ).all()
    newest_stored = {row.mmsi: _ensure_utc(row.time) for row in rows}
    latest = []
    for record in records:
        if record.last_seen is None or record.last_lat is None or record.last_lon is None:
            continue
        v_time = _ensure_utc(record.last_seen)
        in_window = (
            (_ensure_utc(start_time) <= v_time <= _ensure_utc(end_time)) if (start_time and end_time)
            else (v_time > cutoff if cutoff is not None else True)
        )
        if in_window and (record.mmsi not in newest_stored or v_time > newest_stored[record.mmsi]):
            latest.append(SimpleNamespace(
                time=v_time, mmsi=record.mmsi, latitude=record.last_lat, longitude=record.last_lon,
                speed=record.last_speed, course=record.last_course, heading=None,
                draft=record.draft, source=record.last_source,
            ))
    if latest:
        rows = sorted([*rows, *latest], key=lambda row: _ensure_utc(row.time))

    # Filter out invalid coordinates and physically impossible teleport/spoofing spikes
    rows, _ = despike_positions(rows)

    if max_points > 0 and len(rows) > max_points:
        step = max(1, len(rows) // max_points)
        sampled = list(rows[::step])
        if sampled[-1] != rows[-1]:
            sampled.append(rows[-1])
        rows = sampled

    return TrailResponse(
        mmsi=mmsi,
        positions=[
            PositionResponse(
                time=r.time,
                mmsi=r.mmsi,
                latitude=r.latitude,
                longitude=r.longitude,
                speed=r.speed,
                course=r.course,
                heading=r.heading,
                draft=r.draft,
                source=r.source,
            )
            for r in rows
        ],
        joined=[
            JoinedMmsi(mmsi=record.mmsi, name=record.name, probable=record.mmsi in hull.probable)
            for record in records
            if record.mmsi != mmsi
        ],
    )


@router.get("/{mmsi}/voyage-profile")
async def get_vessel_voyage_profile(
    mmsi: int,
    hours: int = Query(168, ge=1, le=24 * 90),
    max_points: int = Query(1500, ge=50, le=5000),
    db: AsyncSession = Depends(get_db),
):
    """Time series of speed, draft, distance to destination port and a geometry-derived state.

    State (at_port / anchorage / approaching / in_transit) is derived from the position's
    location relative to port berth/anchorage zones and distance to the destination, not
    from the classifier's stored operational_state.
    """
    from sqlalchemy import func as sa_func
    from app.services.voyage_profile import PortGeometry, build_profile
    from app.utils.port_zones import parse_geojson_zone

    vessel = (await db.execute(select(Vessel).where(Vessel.mmsi == mmsi))).scalar_one_or_none()
    if not vessel:
        raise HTTPException(status_code=404, detail="Vessel not found")

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = list(
        (
            await db.execute(
                select(
                    VesselPosition.time, VesselPosition.mmsi, VesselPosition.latitude,
                    VesselPosition.longitude, VesselPosition.speed, VesselPosition.course,
                    VesselPosition.heading, VesselPosition.draft, VesselPosition.source,
                )
                .where(VesselPosition.mmsi == mmsi, VesselPosition.time > cutoff)
                .order_by(VesselPosition.time.asc())
            )
        ).all()
    )
    rows, _ = despike_positions(rows)
    if len(rows) > max_points:
        step = max(1, len(rows) // max_points)
        sampled = rows[::step]
        if sampled[-1] is not rows[-1]:
            sampled.append(rows[-1])
        rows = sampled

    port_rows = (
        await db.execute(
            select(
                Port.id, Port.name, Port.latitude, Port.longitude,
                sa_func.ST_AsGeoJSON(Port.berth_boundary).label("berth"),
                sa_func.ST_AsGeoJSON(Port.anchorage_boundary).label("anch"),
            )
        )
    ).all()
    ports = [
        PortGeometry(
            id=r.id, name=r.name, lat=r.latitude, lon=r.longitude,
            berth_zone=parse_geojson_zone(r.berth), anchorage_zone=parse_geojson_zone(r.anch),
        )
        for r in port_rows
    ]

    schedule = await get_vessel_schedule(mmsi, db)
    profile = build_profile(rows, ports, schedule.destination_lat, schedule.destination_lon)

    return {
        "mmsi": mmsi,
        "name": vessel.name,
        "hours": hours,
        "destination": {
            "raw": vessel.destination,
            "name": schedule.resolved_destination_name,
            "lat": schedule.destination_lat,
            "lon": schedule.destination_lon,
        },
        "points": [{**p, "time": p["time"].isoformat()} for p in profile],
    }


@router.get("/{mmsi}/cargo-events", response_model=list[CargoEventResponse])
async def get_vessel_cargo_events(
    mmsi: int,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Get cargo load/unload events for a vessel."""
    query = (
        select(CargoEvent)
        .where(CargoEvent.mmsi == mmsi)
        .order_by(desc(CargoEvent.created_at))
        .limit(limit)
    )
    result = await db.execute(query)
    events = result.scalars().all()
    return [CargoEventResponse.model_validate(e) for e in events]
