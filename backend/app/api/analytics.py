"""Analytics API endpoints — supply chain analysis and fleet statistics."""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func, and_, desc, or_, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    Vessel, CargoEvent, VoyageLeg, Port,
    AISGap, STSEvent, ChokepointTransit,
    DataCoverageDaily, MarketBarDaily, OilMarketSnapshot,
)
from app.services.chokepoint_traffic import get_chokepoint_statuses, load_counted_days
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS
from app.services.ship_records import is_latest_record
from app.schemas import (
    FlowDataPoint, VolumeOverTime, TopRoute,
    FleetStatus, DashboardStats, CargoEventResponse,
    IngestionDataPoint, PositionSourceStat,
)
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/dashboard", response_model=DashboardStats)
async def get_dashboard(db: AsyncSession = Depends(get_db)):
    """Get dashboard summary stats."""
    now = datetime.now(timezone.utc)
    tanker_len_filter = and_(commercial_tanker_filter(Vessel), is_latest_record(Vessel))

    # Fleet counts
    total = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter)
    )).scalar() or 0
    in_transit = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.last_speed > 3)
    )).scalar() or 0
    at_port = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.last_speed <= 1)
    )).scalar() or 0
    loaded = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.cargo_status == "laden")
    )).scalar() or 0
    ballast = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.cargo_status == "ballast")
    )).scalar() or 0

    # Dark vessels
    currently_dark = (await db.execute(
        select(func.count()).select_from(AISGap).where(
            and_(AISGap.status.in_(["dark", "extended_dark"]), AISGap.gap_end.is_(None))
        )
    )).scalar() or 0
    out_of_range = (await db.execute(
        select(func.count()).select_from(AISGap).where(
            and_(AISGap.status == "out_of_coverage", AISGap.gap_end.is_(None))
        )
    )).scalar() or 0

    # Ongoing STS events (must still be open, i.e. end_time IS NULL)
    ongoing_sts = (await db.execute(
        select(func.count()).select_from(STSEvent).where(
            and_(
                STSEvent.status.in_(["detected", "ongoing"]),
                STSEvent.end_time.is_(None),
            )
        )
    )).scalar() or 0

    # Live congested chokepoints (shared logic with /api/alerts/chokepoints)
    chokepoints = await get_chokepoint_statuses(db)
    congested_chokepoints = sum(1 for c in chokepoints if c.congestion_status == "congested")

    # Recent cargo events (last 24h)
    cutoff_24h = now - timedelta(hours=24)
    cargo_q = (
        select(CargoEvent, Port.name.label("port_name"))
        .outerjoin(Port, CargoEvent.port_id == Port.id)
        .where(CargoEvent.created_at > cutoff_24h)
        .order_by(desc(CargoEvent.created_at))
        .limit(10)
    )
    cargo_result = await db.execute(cargo_q)
    recent_cargo_rows = cargo_result.all()

    cargo_events_formatted = []
    for row in recent_cargo_rows:
        evt = row.CargoEvent
        # Add the label result as an attribute so model_validate can pick it up
        evt.port_name = row.port_name
        cargo_events_formatted.append(CargoEventResponse.model_validate(evt))

    # Daily volume
    volume_result = await db.execute(
        select(func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0))
        .where(CargoEvent.created_at > cutoff_24h)
    )
    daily_volume = volume_result.scalar() or 0

    # Active alerts = dark + ongoing sts + congested chokepoints
    active_alerts = currently_dark + ongoing_sts + congested_chokepoints

    return DashboardStats(
        fleet=FleetStatus(
            total_vessels=total,
            in_transit=in_transit,
            at_port=at_port,
            currently_dark=currently_dark,
            out_of_range=out_of_range,
            loaded=loaded,
            ballast=ballast,
        ),
        active_alerts=active_alerts,
        ongoing_sts_events=ongoing_sts,
        congested_chokepoints=congested_chokepoints,
        recent_cargo_events=cargo_events_formatted,
        daily_volume_barrels=daily_volume,
    )


@router.get("/flow", response_model=list[FlowDataPoint])
async def get_oil_flow(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get oil flow between regions (aggregated cargo events)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    # Join cargo events with ports to get regions
    query = (
        select(
            Port.region.label("source_region"),
            func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0).label("volume"),
            func.count().label("count"),
        )
        .join(Port, CargoEvent.port_id == Port.id)
        .where(and_(
            CargoEvent.created_at > cutoff,
            CargoEvent.event_type == "loading",
        ))
        .group_by(Port.region)
        .order_by(desc("volume"))
    )
    result = await db.execute(query)
    rows = result.all()

    return [
        FlowDataPoint(
            source_region=row.source_region or "Unknown",
            destination_region="Global",
            volume_barrels=float(row.volume),
            vessel_count=row.count,
        )
        for row in rows
    ]


@router.get("/volume", response_model=list[VolumeOverTime])
async def get_volume_over_time(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get estimated oil volume moved over time."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    query = (
        select(
            func.date_trunc("day", CargoEvent.created_at).label("date"),
            func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0).label("volume"),
            func.count().label("count"),
        )
        .where(CargoEvent.created_at > cutoff)
        .group_by("date")
        .order_by("date")
    )
    result = await db.execute(query)
    rows = result.all()

    return [
        VolumeOverTime(
            date=str(row.date.date()) if row.date else "",
            volume_barrels=float(row.volume),
            event_count=row.count,
        )
        for row in rows
    ]


@router.get("/top-routes", response_model=list[TopRoute])
async def get_top_routes(
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Get most trafficked tanker routes."""
    from sqlalchemy.orm import aliased
    origin = aliased(Port)
    dest = aliased(Port)

    query = (
        select(
            origin.name.label("origin_port"),
            dest.name.label("dest_port"),
            func.count().label("voyage_count"),
            func.coalesce(func.sum(VoyageLeg.estimated_volume_barrels), 0).label("total_volume"),
        )
        .join(origin, VoyageLeg.origin_port_id == origin.id)
        .join(dest, VoyageLeg.destination_port_id == dest.id)
        .group_by(origin.name, dest.name)
        .order_by(desc("voyage_count"))
        .limit(limit)
    )
    result = await db.execute(query)
    rows = result.all()

    return [
        TopRoute(
            origin_port=row.origin_port,
            destination_port=row.dest_port,
            voyage_count=row.voyage_count,
            total_volume_barrels=float(row.total_volume),
        )
        for row in rows
    ]


@router.get("/fleet-status", response_model=FleetStatus)
async def get_fleet_status(db: AsyncSession = Depends(get_db)):
    """Get current fleet status breakdown."""
    tanker_len_filter = and_(commercial_tanker_filter(Vessel), is_latest_record(Vessel))
    total = (await db.execute(select(func.count()).select_from(Vessel).where(tanker_len_filter))).scalar() or 0
    in_transit = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.last_speed > 3)
    )).scalar() or 0
    at_port = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.last_speed <= 1)
    )).scalar() or 0
    loaded = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.cargo_status == "laden")
    )).scalar() or 0
    ballast = (await db.execute(
        select(func.count()).select_from(Vessel).where(tanker_len_filter, Vessel.cargo_status == "ballast")
    )).scalar() or 0
    currently_dark = (await db.execute(
        select(func.count()).select_from(AISGap).where(
            and_(AISGap.status.in_(["dark", "extended_dark"]), AISGap.gap_end.is_(None))
        )
    )).scalar() or 0
    out_of_range = (await db.execute(
        select(func.count()).select_from(AISGap).where(
            and_(AISGap.status == "out_of_coverage", AISGap.gap_end.is_(None))
        )
    )).scalar() or 0

    return FleetStatus(
        total_vessels=total,
        in_transit=in_transit,
        at_port=at_port,
        currently_dark=currently_dark,
        out_of_range=out_of_range,
        loaded=loaded,
        ballast=ballast,
    )


@router.get("/ingestion", response_model=list[IngestionDataPoint])
async def get_ingestion_analytics(
    hours: int = Query(24, ge=1, le=168),
    db: AsyncSession = Depends(get_db),
):
    """Get data ingestion analytics — row counts per time bucket across all tables.

    Useful for monitoring WebSocket health and data pipeline throughput.
    Returns counts of new rows added to vessel_positions, chokepoint_transits,
    sts_events, ais_gaps, and cargo_events over time.
    """
    # Dynamic bucket size based on time range
    if hours <= 6:
        bucket = "1 minute"
    elif hours <= 24:
        bucket = "5 minutes"
    else:
        bucket = "30 minutes"

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    # Query hypertables with time_bucket, regular tables with date_trunc
    queries = {
        "vessel_positions": text(f"""
            SELECT time_bucket('{bucket}', time) AS bucket, COUNT(*) AS cnt
            FROM vessel_positions
            WHERE time > :cutoff
            GROUP BY bucket ORDER BY bucket
        """),
        "chokepoint_transits": text(f"""
            SELECT time_bucket('{bucket}', time) AS bucket, COUNT(*) AS cnt
            FROM chokepoint_transits
            WHERE time > :cutoff
            GROUP BY bucket ORDER BY bucket
        """),
        "sts_events": text(f"""
            SELECT date_trunc('minute', created_at) -
                   (EXTRACT(minute FROM created_at)::int
                    % {_bucket_minutes(bucket)}) * INTERVAL '1 minute' AS bucket,
                   COUNT(*) AS cnt
            FROM sts_events
            WHERE created_at > :cutoff
            GROUP BY bucket ORDER BY bucket
        """),
        "ais_gaps": text(f"""
            SELECT date_trunc('minute', created_at) -
                   (EXTRACT(minute FROM created_at)::int
                    % {_bucket_minutes(bucket)}) * INTERVAL '1 minute' AS bucket,
                   COUNT(*) AS cnt
            FROM ais_gaps
            WHERE created_at > :cutoff
            GROUP BY bucket ORDER BY bucket
        """),
        "cargo_events": text(f"""
            SELECT date_trunc('minute', created_at) -
                   (EXTRACT(minute FROM created_at)::int
                    % {_bucket_minutes(bucket)}) * INTERVAL '1 minute' AS bucket,
                   COUNT(*) AS cnt
            FROM cargo_events
            WHERE created_at > :cutoff
            GROUP BY bucket ORDER BY bucket
        """),
    }

    # Collect all results into a merged dict keyed by timestamp
    merged: dict[str, dict[str, int]] = {}

    for table_name, query in queries.items():
        try:
            result = await db.execute(query, {"cutoff": cutoff})
            for row in result.all():
                ts = row.bucket.isoformat() if row.bucket else ""
                if ts not in merged:
                    merged[ts] = {}
                merged[ts][table_name] = row.cnt
        except Exception:
            # Table might not exist yet or query might fail — skip gracefully
            continue

    # Build sorted response
    sorted_timestamps = sorted(merged.keys())
    return [
        IngestionDataPoint(
            timestamp=ts,
            vessel_positions=merged[ts].get("vessel_positions", 0),
            chokepoint_transits=merged[ts].get("chokepoint_transits", 0),
            sts_events=merged[ts].get("sts_events", 0),
            ais_gaps=merged[ts].get("ais_gaps", 0),
            cargo_events=merged[ts].get("cargo_events", 0),
        )
        for ts in sorted_timestamps
    ]


def _bucket_minutes(bucket: str) -> int:
    """Convert bucket string to minutes for date_trunc math."""
    if "1 minute" in bucket and "30" not in bucket:
        return 1
    if "5 minute" in bucket:
        return 5
    if "30 minute" in bucket:
        return 30
    return 5


@router.get("/position-sources", response_model=list[PositionSourceStat])
async def get_position_sources(
    hours: int = Query(24, ge=1, le=720, description="Lookback window in hours"),
    db: AsyncSession = Depends(get_db),
):
    """Get vessel position count and percentage split by AIS data source."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    query = text("""
        SELECT COALESCE(source, 'unknown') AS source, COUNT(*) AS cnt
        FROM vessel_positions
        WHERE time > :cutoff
        GROUP BY 1
        ORDER BY cnt DESC
    """)
    result = await db.execute(query, {"cutoff": cutoff})
    rows = result.all()
    total = sum(r.cnt for r in rows)
    if total == 0:
        return []

    return [
        PositionSourceStat(
            source=r.source,
            count=r.cnt,
            percentage=round((r.cnt / total) * 100.0, 1),
        )
        for r in rows
    ]


@router.get("/sanctions")
async def get_sanctioned_vessels(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Get tracked tankers matching the US Treasury OFAC SDN sanctions list.

    ``matched_otherwise`` holds ships listed through another MMSI of the same ship or an IMO they
    sent before; those with ``certain: false`` are only possibly sanctioned, which includes ships
    whose own MMSI is listed but no IMO, name or call sign confirms it. ``refused_mmsis`` are on
    the list for a ship with another IMO, which used that MMSI before.
    """
    from app.models import OfacSanctionedVessel
    from app.services.sanctions import carried_sanctions, find_sanctions, refused_mmsis

    total_ofac = (await db.execute(select(func.count()).select_from(OfacSanctionedVessel))).scalar() or 0
    listed = select(Vessel).where(
        or_(
            Vessel.imo.in_(select(OfacSanctionedVessel.imo).where(OfacSanctionedVessel.imo.isnot(None))),
            Vessel.mmsi.in_(select(OfacSanctionedVessel.mmsi).where(OfacSanctionedVessel.mmsi.isnot(None))),
        )
    )
    ships = (await db.execute(listed.order_by(Vessel.mmsi))).scalars().all()
    sanctions = await find_sanctions(db, ships)
    otherwise = carried_sanctions()
    matched = [
        (ship, sanctions[ship.mmsi]) for ship in ships if ship.mmsi not in otherwise and ship.mmsi in sanctions and sanctions[ship.mmsi].certain
    ][:limit]

    return {
        "total_ofac_vessels": total_ofac,
        "matched_tracked_count": len(matched),
        "vessels": [
            {
                "mmsi": ship.mmsi,
                "imo": ship.imo,
                "name": ship.name or match.listed_name,
                "flag": ship.flag,
                "last_lat": ship.last_lat,
                "last_lon": ship.last_lon,
                "last_speed": ship.last_speed,
                "last_seen": ship.last_seen.isoformat() if ship.last_seen else None,
                "program": match.program,
            }
            for ship, match in matched
        ],
        "matched_otherwise": [{"mmsi": mmsi, **match.model_dump()} for mmsi, match in sorted(otherwise.items())],
        "refused_mmsis": refused_mmsis(),
    }


def _classify_flow_status(
    delta_pct: Optional[float],
    baseline_days: int,
) -> str:
    """Classify oil flow regime from % deviation vs 30d completed-day baseline."""
    if baseline_days < 5 or delta_pct is None:
        return "low_data"
    if delta_pct <= -25.0:
        return "disrupted"
    if delta_pct <= -10.0:
        return "tightening"
    if delta_pct >= 15.0:
        return "elevated"
    return "normal"


async def _optional_rows(db: AsyncSession, what: str, query) -> list:
    """Rows of a series that the chart can do without. In a savepoint, so a failure doesn't break later queries."""
    try:
        async with db.begin_nested():
            return list((await db.execute(query)).all())
    except SQLAlchemyError as e:
        logger.error(f"Oil flow chart has no {what}: {type(e).__name__}: {str(e).splitlines()[0]}")
        return []


@router.get("/oil-flow-pulse")
async def get_oil_flow_pulse(
    days: int = Query(30, ge=7, le=180),
    chokepoint_id: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Headline seaborne oil flow pulse + selectable daily feature time-series.

    Computes deduplicated commercial-tanker laden barrels moved across tracked
    chokepoints (last 24h rolling vs 30-day completed-day baseline), laden vs.
    ballast split, floating storage (laden stationary >=7d), per-chokepoint
    breakdown, and a unified daily feature series (X = days, Y = chosen feature).
    """
    from app.utils.cargo import LADEN_BARRELS_PER_DWT

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.date()
    series_days = max(days, 30)  # always fetch >=30d for 30d baseline
    since_ts = now_utc - timedelta(days=series_days + 1)
    since_24h = now_utc - timedelta(hours=24)
    # Asked first: a query below that fails is skipped, but no later one works in the same transaction

    params_base = {
        "since_ts": since_ts,
        "since_24h": since_24h,
        "bbl_per_dwt": LADEN_BARRELS_PER_DWT,
        "max_silence": DAY_KNOWN_MAX_SILENCE_HOURS,
    }

    # 1. Deduplicated daily chokepoint transits (1 entry per vessel per chokepoint per UTC day)
    daily_cp_rows = (
        await db.execute(
            text(f"""
                WITH dedup AS (
                    SELECT DISTINCT ON (DATE(ct.passed_at AT TIME ZONE 'UTC'), ct.chokepoint_id, ct.mmsi)
                        DATE(ct.passed_at AT TIME ZONE 'UTC') AS day,
                        ct.chokepoint_id,
                        c.name AS chokepoint_name,
                        ct.mmsi,
                        COALESCE(NULLIF(ct.cargo_status, ''), NULLIF(v.cargo_status, ''), 'unknown') AS eff_cargo,
                        COALESCE(v.dwt, 0.0) AS dwt,
                        COALESCE(
                            ct.estimated_barrels,
                            CASE
                                WHEN COALESCE(NULLIF(ct.cargo_status, ''), NULLIF(v.cargo_status, '')) = 'laden'
                                THEN COALESCE(v.dwt, 0.0) * :bbl_per_dwt
                                ELSE 0.0
                            END
                        ) AS eff_bbl
                    FROM chokepoint_passages ct
                    JOIN chokepoints c ON c.id = ct.chokepoint_id
                    JOIN vessels v ON v.mmsi = ct.mmsi
                    WHERE ct.passed_at >= :since_ts AND ct.silence_hours <= :max_silence
                      AND (COALESCE(v.length, 0) >= 120 OR COALESCE(v.dwt, 0) >= 10000)
                    ORDER BY DATE(ct.passed_at AT TIME ZONE 'UTC'), ct.chokepoint_id, ct.mmsi, ct.passed_at DESC
                )
                SELECT
                    day,
                    chokepoint_id,
                    chokepoint_name,
                    COUNT(*) AS total_transits,
                    COUNT(*) FILTER (WHERE eff_cargo = 'laden') AS laden_transits,
                    COUNT(*) FILTER (WHERE eff_cargo = 'ballast') AS ballast_transits,
                    COUNT(*) FILTER (WHERE eff_cargo NOT IN ('laden', 'ballast')) AS unknown_transits,
                    COALESCE(SUM(eff_bbl) FILTER (WHERE eff_cargo = 'laden'), 0.0) AS laden_bbl,
                    COALESCE(SUM(dwt) FILTER (WHERE eff_cargo = 'laden' AND dwt > 0), 0.0) AS laden_dwt_sum,
                    COUNT(*) FILTER (WHERE eff_cargo = 'laden' AND dwt > 0) AS laden_dwt_cnt
                FROM dedup
                GROUP BY day, chokepoint_id, chokepoint_name
                ORDER BY day ASC
            """),
            params_base,
        )
    ).all()

    # Leave out days without a number, so that they pull no average down
    counted = await load_counted_days(db, since_ts.date())
    daily_cp_rows = [r for r in daily_cp_rows if r.day == today_utc or r.day in counted.get(r.chokepoint_id, ())]
    counted_days = set().union(*(d for cp_id, d in counted.items() if chokepoint_id in (None, cp_id)))

    # 2. Rolling last-24h deduplicated transits (avoids partial-day bias)
    rolling_24h_rows = (
        await db.execute(
            text("""
                WITH dedup24 AS (
                    SELECT DISTINCT ON (ct.chokepoint_id, ct.mmsi)
                        ct.chokepoint_id,
                        c.name AS chokepoint_name,
                        ct.mmsi,
                        COALESCE(NULLIF(ct.cargo_status, ''), NULLIF(v.cargo_status, ''), 'unknown') AS eff_cargo,
                        COALESCE(v.dwt, 0.0) AS dwt,
                        COALESCE(
                            ct.estimated_barrels,
                            CASE
                                WHEN COALESCE(NULLIF(ct.cargo_status, ''), NULLIF(v.cargo_status, '')) = 'laden'
                                THEN COALESCE(v.dwt, 0.0) * :bbl_per_dwt
                                ELSE 0.0
                            END
                        ) AS eff_bbl
                    FROM chokepoint_passages ct
                    JOIN chokepoints c ON c.id = ct.chokepoint_id
                    JOIN vessels v ON v.mmsi = ct.mmsi
                    WHERE ct.passed_at >= :since_24h AND ct.silence_hours <= :max_silence
                      AND (COALESCE(v.length, 0) >= 120 OR COALESCE(v.dwt, 0) >= 10000)
                    ORDER BY ct.chokepoint_id, ct.mmsi, ct.passed_at DESC
                )
                SELECT
                    chokepoint_id,
                    chokepoint_name,
                    COUNT(*) AS total_transits,
                    COUNT(*) FILTER (WHERE eff_cargo = 'laden') AS laden_transits,
                    COUNT(*) FILTER (WHERE eff_cargo = 'ballast') AS ballast_transits,
                    COUNT(*) FILTER (WHERE eff_cargo NOT IN ('laden', 'ballast')) AS unknown_transits,
                    COALESCE(SUM(eff_bbl) FILTER (WHERE eff_cargo = 'laden'), 0.0) AS laden_bbl
                FROM dedup24
                GROUP BY chokepoint_id, chokepoint_name
            """),
            {"since_24h": since_24h, "bbl_per_dwt": LADEN_BARRELS_PER_DWT, "max_silence": DAY_KNOWN_MAX_SILENCE_HOURS},
        )
    ).all()

    # 3. Live floating storage & in-transit laden oil on water (last 24h active laden tankers)
    live_water = (
        await db.execute(
            text("""
                SELECT
                    COUNT(*) FILTER (
                        WHERE operational_state = 'floating_storage'
                           OR (
                               operational_state IN ('anchored_waiting', 'idle_drifting')
                               AND state_since IS NOT NULL
                               AND state_since <= NOW() - INTERVAL '7 days'
                           )
                    ) AS floating_storage_vessels,
                    COALESCE(SUM(COALESCE(dwt, 0.0) * :bbl_per_dwt) FILTER (
                        WHERE operational_state = 'floating_storage'
                           OR (
                               operational_state IN ('anchored_waiting', 'idle_drifting')
                               AND state_since IS NOT NULL
                               AND state_since <= NOW() - INTERVAL '7 days'
                           )
                    ), 0.0) AS floating_storage_bbl,
                    COUNT(*) FILTER (WHERE operational_state = 'in_transit_laden') AS in_transit_laden_vessels,
                    COALESCE(SUM(COALESCE(dwt, 0.0) * :bbl_per_dwt) FILTER (
                        WHERE operational_state = 'in_transit_laden'
                    ), 0.0) AS in_transit_laden_bbl
                FROM vessels
                WHERE last_seen >= NOW() - INTERVAL '24 hours'
                  AND superseded_by_mmsi IS NULL
                  AND cargo_status = 'laden'
                  AND (COALESCE(length, 0) >= 120 OR COALESCE(dwt, 0) >= 10000)
            """),
            {"bbl_per_dwt": LADEN_BARRELS_PER_DWT},
        )
    ).one()

    # 4. Daily contextual series: port cargo, floating storage + dark ships, Brent close
    cargo_day = func.date(func.timezone("UTC", func.coalesce(CargoEvent.departure_time, CargoEvent.created_at)))
    cargo_rows = await _optional_rows(
        db, "port cargo",
        select(cargo_day.label("day"), func.sum(CargoEvent.estimated_volume_barrels).label("bbl"))
        .where(func.coalesce(CargoEvent.departure_time, CargoEvent.created_at) >= since_ts)
        .group_by("day"),
    )
    cargo_daily_map = {str(r.day): round(float(r.bbl or 0.0) / 1e6, 2) for r in cargo_rows}

    snap_rows = await _optional_rows(
        db, "daily fleet counts",
        select(
            OilMarketSnapshot.snapshot_date.label("day"),
            OilMarketSnapshot.floating_storage_count.label("floating_storage_vessels"),
            OilMarketSnapshot.dark_vessels_count.label("dark_vessels"),
        ).where(OilMarketSnapshot.snapshot_date >= today_utc - timedelta(days=days + 1)),
    )
    snap_daily_map = {
        str(r.day): {"floating_storage_vessels": r.floating_storage_vessels, "dark_vessels": r.dark_vessels}
        for r in snap_rows
    }

    blind_rows = await _optional_rows(
        db, "days without positions",
        select(DataCoverageDaily.stat_date.label("day")).where(
            DataCoverageDaily.stat_date >= today_utc - timedelta(days=days + 1), DataCoverageDaily.status == "blind"
        ),
    )
    blind_days = {r.day for r in blind_rows}

    brent_rows = await _optional_rows(
        db, "Brent price",
        select(MarketBarDaily.bar_date.label("day"), MarketBarDaily.close).where(
            MarketBarDaily.symbol == "BZ=F", MarketBarDaily.bar_date >= today_utc - timedelta(days=days + 5)
        ),
    )
    brent_daily_map = {str(r.day): round(float(r.close), 2) for r in brent_rows}

    # Aggregate per-chokepoint baselines (completed UTC days in last 30d, excluding today_utc)
    baseline_start = today_utc - timedelta(days=30)
    recent_7d_start = today_utc - timedelta(days=7)

    cp_meta: dict[int, dict] = {}
    for r in daily_cp_rows:
        cp_id = int(r.chokepoint_id)
        entry = cp_meta.setdefault(
            cp_id,
            {
                "chokepoint_id": cp_id,
                "name": r.chokepoint_name,
                "days_30d": {},
                "days_7d": {},
            },
        )
        d = r.day
        if baseline_start <= d < today_utc:
            entry["days_30d"][d] = float(r.laden_bbl or 0.0) / 1e6
        if recent_7d_start <= d < today_utc:
            entry["days_7d"][d] = float(r.laden_bbl or 0.0) / 1e6

    r24_by_cp = {int(r.chokepoint_id): r for r in rolling_24h_rows}
    for cp_id, r in r24_by_cp.items():
        cp_meta.setdefault(
            cp_id,
            {"chokepoint_id": cp_id, "name": r.chokepoint_name, "days_30d": {}, "days_7d": {}},
        )

    chokepoints_out = []
    for cp_id, meta in cp_meta.items():
        r24 = r24_by_cp.get(cp_id)
        laden_24h_mbbl = round(float(r24.laden_bbl or 0.0) / 1e6, 2) if r24 else 0.0
        laden_24h_cnt = int(r24.laden_transits or 0) if r24 else 0
        ballast_24h_cnt = int(r24.ballast_transits or 0) if r24 else 0
        unknown_24h_cnt = int(r24.unknown_transits or 0) if r24 else 0
        total_24h_cnt = int(r24.total_transits or 0) if r24 else 0
        cov_24h = round(((laden_24h_cnt + ballast_24h_cnt) / total_24h_cnt) * 100.0, 1) if total_24h_cnt > 0 else None

        vals_30 = list(meta["days_30d"].values())
        vals_7 = list(meta["days_7d"].values())
        base_30 = round(sum(vals_30) / len(vals_30), 2) if vals_30 else None
        avg_7 = round(sum(vals_7) / len(vals_7), 2) if vals_7 else None
        delta_pct = (
            round(((laden_24h_mbbl - base_30) / base_30) * 100.0, 1)
            if base_30 is not None and base_30 > 0
            else None
        )
        chokepoints_out.append(
            {
                "chokepoint_id": cp_id,
                "name": meta["name"],
                "laden_mbbl_24h": laden_24h_mbbl,
                "laden_mbbl_7d_avg": avg_7,
                "baseline_30d_mbbl_d": base_30,
                "baseline_days": len(vals_30),
                "delta_vs_30d_pct": delta_pct,
                "status": _classify_flow_status(delta_pct, len(vals_30)),
                "laden_vessels_24h": laden_24h_cnt,
                "ballast_vessels_24h": ballast_24h_cnt,
                "unknown_vessels_24h": unknown_24h_cnt,
                "coverage_pct": cov_24h,
            }
        )
    chokepoints_out.sort(key=lambda x: (x["baseline_30d_mbbl_d"] or 0.0, x["laden_mbbl_24h"]), reverse=True)

    # Aggregate daily_series for selected chokepoint_id (or all chokepoints)
    daily_agg: dict = {}
    for r in daily_cp_rows:
        if chokepoint_id is not None and int(r.chokepoint_id) != chokepoint_id:
            continue
        d = r.day
        slot = daily_agg.setdefault(
            d,
            {
                "total": 0,
                "laden": 0,
                "ballast": 0,
                "unknown": 0,
                "laden_bbl": 0.0,
                "laden_dwt_sum": 0.0,
                "laden_dwt_cnt": 0,
            },
        )
        slot["total"] += int(r.total_transits or 0)
        slot["laden"] += int(r.laden_transits or 0)
        slot["ballast"] += int(r.ballast_transits or 0)
        slot["unknown"] += int(r.unknown_transits or 0)
        slot["laden_bbl"] += float(r.laden_bbl or 0.0)
        slot["laden_dwt_sum"] += float(r.laden_dwt_sum or 0.0)
        slot["laden_dwt_cnt"] += int(r.laden_dwt_cnt or 0)

    # Selected-scope 24h headline numbers
    sel_24_rows = [
        r for r in rolling_24h_rows
        if chokepoint_id is None or int(r.chokepoint_id) == chokepoint_id
    ]
    oil_24h_mbbl = round(sum(float(r.laden_bbl or 0.0) for r in sel_24_rows) / 1e6, 2)
    laden_24h = sum(int(r.laden_transits or 0) for r in sel_24_rows)
    ballast_24h = sum(int(r.ballast_transits or 0) for r in sel_24_rows)
    unknown_24h = sum(int(r.unknown_transits or 0) for r in sel_24_rows)
    total_24h = sum(int(r.total_transits or 0) for r in sel_24_rows)
    known_24h = laden_24h + ballast_24h
    laden_share_24h = round((laden_24h / known_24h) * 100.0, 1) if known_24h > 0 else None
    coverage_24h = round((known_24h / total_24h) * 100.0, 1) if total_24h > 0 else None

    # Selected-scope 30d completed-day baseline
    completed_30d_mbbl = [
        slot["laden_bbl"] / 1e6
        for d, slot in daily_agg.items()
        if baseline_start <= d < today_utc and slot["total"] > 0
    ]
    baseline_30d_mbbl = (
        round(sum(completed_30d_mbbl) / len(completed_30d_mbbl), 2)
        if completed_30d_mbbl
        else None
    )
    delta_30d_pct = (
        round(((oil_24h_mbbl - baseline_30d_mbbl) / baseline_30d_mbbl) * 100.0, 1)
        if baseline_30d_mbbl is not None and baseline_30d_mbbl > 0
        else None
    )

    live_fs_vessels = int(live_water.floating_storage_vessels or 0)
    live_fs_mbbl = round(float(live_water.floating_storage_bbl or 0.0) / 1e6, 2)
    live_transit_vessels = int(live_water.in_transit_laden_vessels or 0)
    live_transit_mbbl = round(float(live_water.in_transit_laden_bbl or 0.0) / 1e6, 2)

    # Build contiguous daily series for the requested `days` window
    series_start = today_utc - timedelta(days=days - 1)
    daily_series = []
    prior_brent_days = [k for k in brent_daily_map if k < series_start.isoformat()]
    last_brent: Optional[float] = brent_daily_map[max(prior_brent_days)] if prior_brent_days else None
    for i in range(days):
        d = series_start + timedelta(days=i)
        d_str = d.isoformat()
        slot = daily_agg.get(d)
        if d_str in brent_daily_map:
            last_brent = brent_daily_map[d_str]
        snap = snap_daily_map.get(d_str, {})
        fs_val = live_fs_vessels if d == today_utc else snap.get("floating_storage_vessels")

        if slot:
            known = slot["laden"] + slot["ballast"]
            laden_share = round((slot["laden"] / known) * 100.0, 1) if known > 0 else None
            cov = round((known / slot["total"]) * 100.0, 1) if slot["total"] > 0 else None
            avg_dwt_kt = (
                round((slot["laden_dwt_sum"] / slot["laden_dwt_cnt"]) / 1000.0, 1)
                if slot["laden_dwt_cnt"] > 0
                else None
            )
            daily_series.append(
                {
                    "date": d_str,
                    "is_partial_day": d == today_utc,
                    "laden_mbbl": round(slot["laden_bbl"] / 1e6, 2),
                    "laden_transits": slot["laden"],
                    "ballast_transits": slot["ballast"],
                    "unknown_transits": slot["unknown"],
                    "total_transits": slot["total"],
                    "laden_share_pct": laden_share,
                    "coverage_pct": cov,
                    "avg_laden_dwt_kt": avg_dwt_kt,
                    "cargo_events_mbbl": cargo_daily_map.get(d_str, None if d in blind_days else 0.0),
                    "floating_storage_vessels": fs_val,
                    "dark_vessels": snap.get("dark_vessels"),
                    "brent_close": last_brent,
                }
            )
        else:
            daily_series.append(
                {
                    "date": d_str,
                    "is_partial_day": d == today_utc,
                    "laden_mbbl": 0.0 if d in counted_days else None,
                    "laden_transits": 0 if d in counted_days else None,
                    "ballast_transits": 0 if d in counted_days else None,
                    "unknown_transits": 0 if d in counted_days else None,
                    "total_transits": 0 if d in counted_days else None,
                    "laden_share_pct": None,
                    "coverage_pct": None,
                    "avg_laden_dwt_kt": None,
                    "cargo_events_mbbl": cargo_daily_map.get(d_str, None if d in blind_days else 0.0),
                    "floating_storage_vessels": fs_val,
                    "dark_vessels": snap.get("dark_vessels"),
                    "brent_close": last_brent,
                }
            )

    return {
        "as_of": now_utc.isoformat(),
        "days": days,
        "chokepoint_id": chokepoint_id,
        "headline": {
            "estimated_oil_moved_24h_mbbl": oil_24h_mbbl,
            "baseline_30d_mbbl_d": baseline_30d_mbbl,
            "baseline_days": len(completed_30d_mbbl),
            "delta_vs_30d_pct": delta_30d_pct,
            "status": _classify_flow_status(delta_30d_pct, len(completed_30d_mbbl)),
            "laden_transits_24h": laden_24h,
            "ballast_transits_24h": ballast_24h,
            "unknown_transits_24h": unknown_24h,
            "laden_share_pct": laden_share_24h,
            "coverage_pct": coverage_24h,
            "floating_storage_vessels": live_fs_vessels,
            "floating_storage_mbbl": live_fs_mbbl,
            "in_transit_laden_vessels": live_transit_vessels,
            "in_transit_laden_mbbl": live_transit_mbbl,
        },
        "chokepoints": chokepoints_out,
        "daily_series": daily_series,
    }




async def _cargo_calculation_changed_at(db: AsyncSession, since: datetime) -> Optional[str]:
    """When estimates began to use the present cargo calculation; None if the time shown has no such step."""
    from app.models import OilOnWaterSnapshot
    from app.utils.cargo import CARGO_CALCULATION

    # Older snapshots have no number, which reads as NULL
    is_present = OilOnWaterSnapshot.detail["cargo_calculation"].as_integer() == CARGO_CALCULATION
    first_shown, first_present = (
        await db.execute(
            select(func.min(OilOnWaterSnapshot.time), func.min(OilOnWaterSnapshot.time).filter(is_present)).where(
                OilOnWaterSnapshot.time >= since
            )
        )
    ).one()
    return first_present.isoformat() if first_present is not None and first_present > first_shown else None


@router.get("/oil-on-water")
async def get_oil_on_water(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Barrels aboard the tracked tanker fleet now (a range), its breakdown, and its history.

    Built only from our own AIS (app/utils/oil_on_water.py). The total covers ships heard
    live plus ships carried forward while silent; ships unheard for 30+ days are excluded
    and only extrapolated separately (``untracked_extrapolated_bbl``).
    """
    from app.models import OilOnWaterSnapshot
    from app.services.oil_on_water_estimator import OilOnWaterEstimator

    now_utc = datetime.now(timezone.utc)
    latest = (
        await db.execute(select(OilOnWaterSnapshot).order_by(desc(OilOnWaterSnapshot.time)).limit(1))
    ).scalar_one_or_none()
    if latest is not None:
        as_of, current = latest.time, dict(latest.detail)
    else:  # no snapshot yet (fresh deploy): compute one now, without storing it
        as_of, current = now_utc, (await OilOnWaterEstimator().compute(db, now_utc)).as_dict()

    history_rows = (
        await db.execute(
            select(
                OilOnWaterSnapshot.time,
                OilOnWaterSnapshot.total_bbl,
                OilOnWaterSnapshot.low_bbl,
                OilOnWaterSnapshot.high_bbl,
                OilOnWaterSnapshot.ships_live,
                OilOnWaterSnapshot.ships_carried,
                OilOnWaterSnapshot.detail["ships_superseded"].as_integer().label("ships_superseded"),
                OilOnWaterSnapshot.detail["superseded_bbl"].as_float().label("superseded_bbl"),
            )
            .where(OilOnWaterSnapshot.time >= now_utc - timedelta(days=days))
            .order_by(OilOnWaterSnapshot.time.asc())
        )
    ).all()
    # Older snapshots also counted the previous records of ships that changed their MMSI
    first_deduplicated = next((r for r in history_rows if r.ships_superseded), None)
    has_step = first_deduplicated is not None and history_rows[0].ships_superseded is None
    return {
        "as_of": as_of.isoformat(),
        "method": "own_ais_draft_stock",
        "current": current,
        "counted_once_since": {
            "time": first_deduplicated.time.isoformat(),
            "ships": first_deduplicated.ships_superseded,
            "bbl": round(first_deduplicated.superseded_bbl),
        } if has_step else None,
        "calculation_changed_at": await _cargo_calculation_changed_at(db, now_utc - timedelta(days=days)),
        "history": [
            {
                "time": r.time.isoformat(),
                "total_bbl": round(r.total_bbl),
                "low_bbl": round(r.low_bbl),
                "high_bbl": round(r.high_bbl),
                "ships_live": r.ships_live,
                "ships_carried": r.ships_carried,
            }
            for r in history_rows
        ],
    }


@router.get("/oil-flow")
async def get_barrels_moved(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Barrels moved per day: global flow estimate (a range) and the observed daily series.

    Built only from our own AIS (app/utils/oil_flow.py). ``current`` is null until the
    worker stores its first estimate (a few minutes after start); the global flow inside
    it is null while too few ships are heard on most days to measure turnover.
    """
    from app.models import OilFlowEstimate

    now_utc = datetime.now(timezone.utc)
    latest = (
        await db.execute(select(OilFlowEstimate).order_by(desc(OilFlowEstimate.time)).limit(1))
    ).scalar_one_or_none()
    history_rows = (
        await db.execute(
            select(
                OilFlowEstimate.time,
                OilFlowEstimate.flow_bbl_d,
                OilFlowEstimate.flow_low_bbl_d,
                OilFlowEstimate.flow_high_bbl_d,
                OilFlowEstimate.turnover_per_day,
                OilFlowEstimate.well_observed_ships,
                OilFlowEstimate.observed_loads_bbl_d,
            )
            .where(OilFlowEstimate.time >= now_utc - timedelta(days=days))
            .order_by(OilFlowEstimate.time.asc())
        )
    ).all()

    def _rd(x):
        return round(x) if x is not None else None

    return {
        "as_of": latest.time.isoformat() if latest else None,
        "method": "own_ais_draft_steps_littles_law",
        "calculation_changed_at": await _cargo_calculation_changed_at(db, now_utc - timedelta(days=days)),
        "current": dict(latest.detail) if latest else None,
        "history": [
            {
                "time": r.time.isoformat(),
                "flow_bbl_d": _rd(r.flow_bbl_d),
                "flow_low_bbl_d": _rd(r.flow_low_bbl_d),
                "flow_high_bbl_d": _rd(r.flow_high_bbl_d),
                "turnover_per_day": round(r.turnover_per_day, 5) if r.turnover_per_day is not None else None,
                "well_observed_ships": r.well_observed_ships,
                "observed_loads_bbl_d": _rd(r.observed_loads_bbl_d),
            }
            for r in history_rows
        ],
    }
