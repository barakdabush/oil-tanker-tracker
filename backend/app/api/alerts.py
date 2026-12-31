"""Alerts API endpoints — dark fleet, STS events, chokepoint status."""

from typing import Optional
from datetime import datetime, timezone, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, and_, desc, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import AISGap, ChokepointPassage, Vessel
from app.schemas import (
    AISGapResponse, STSEventResponse,
    ChokepointResponse, ChokepointTransitResponse,
    GNSSSpoofingOverviewResponse,
)
from app.schemas.journey import STSJourneyResponse
from app.services.chokepoint_traffic import get_chokepoint_statuses
from app.services.gnss_spoofing_detector import build_spoofing_overview
from app.services.hull_identity import load_hull
from app.services.ship_records import of_shown_ship
from app.services.sts_journey import build_sts_journey
from app.services.sts_meetings import load_joined_event
from app.utils.dark_ships import possibly_dark
from app.utils.utc_days import start_of_day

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
    """Silent ships: first those that are possibly dark, then those silent in port, at anchor or for an unclear reason."""
    query = select(AISGap, Vessel.name.label("vessel_name")).outerjoin(
        Vessel, Vessel.mmsi == AISGap.mmsi
    ).where(of_shown_ship(AISGap.mmsi))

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
    query = query.order_by(desc(possibly_dark(AISGap)), severity_rank, desc(AISGap.gap_start)).limit(limit)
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
    """Get AIS gap history for a ship, under every MMSI that is surely its own."""
    vessel = await db.get(Vessel, mmsi)
    hull = await load_hull(db, vessel) if vessel else None
    mmsis = set(hull.mmsis) - hull.probable if hull else {mmsi}
    query = (
        select(AISGap)
        .where(AISGap.mmsi.in_(mmsis))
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
    """List recent ship-to-ship transfer events (commercial tankers; in port areas only large pairs at anchor)."""
    from app.services.sts_classification import add_event_types
    from app.services.sts_event_filter import load_valid_sts_events

    statuses = [s.strip() for s in status.split(",") if s.strip()] if status else None
    # Keep a generous floor so spoofing bursts cannot starve small dashboard limits,
    # while preserving SQL status filtering so ?status=confirmed never starves behind
    # hundreds of newer detected rows.
    events = await load_valid_sts_events(
        db,
        start=start_of_day(datetime.now(timezone.utc), days),  # The Alerts page counts them per day
        statuses=statuses,
        deduplicate=deduplicate,
        limit=limit,
        fetch_limit=max(limit * 8 if deduplicate else limit * 4, 500),
    )
    return await add_event_types(db, events)


@router.get("/sts-events/{event_id}", response_model=STSEventResponse)
async def get_sts_event(event_id: UUID, db: AsyncSession = Depends(get_db)):
    """Get detail of an STS meeting, by the id of any of its recordings."""
    event = await load_joined_event(db, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="STS event not found")
    from app.services.sts_classification import add_event_types

    [response] = await add_event_types(db, [event])
    return response


@router.get("/sts-events/{event_id}/journey", response_model=STSJourneyResponse)
async def get_sts_event_journey(
    event_id: UUID,
    days: int = Query(14, ge=1, le=30, description="Days shown before and after the transfer"),
    db: AsyncSession = Depends(get_db),
):
    """Both tankers' voyages on one timeline: source, transfer and destination."""
    event = await load_joined_event(db, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="STS event not found")
    return await build_sts_journey(db, event, days)


# ─── Chokepoints ────────────────────────────────────────────────────────────────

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
    """The tankers that passed a chokepoint, newest first."""
    query = (
        select(ChokepointPassage)
        .where(
            ChokepointPassage.chokepoint_id == cp_id,
            ChokepointPassage.passed_at > datetime.now(timezone.utc) - timedelta(hours=hours),
            of_shown_ship(ChokepointPassage.mmsi),
        )
        .order_by(desc(ChokepointPassage.passed_at))
        .limit(limit)
    )
    return (await db.execute(query)).scalars().all()
