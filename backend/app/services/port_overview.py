"""Ships tied to one port (inside, waiting, heading there) and its figures against the median."""

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataCoverageDaily,
    PortBerthing,
    PortCall,
    PortDailyStat,
    UnlocodePort,
    Vessel,
    VesselSchedule,
)
from app.utils.port_calls import IN_PORT_STATES
from app.utils.port_overview import (
    COUNT_WINDOW_DAYS,
    HISTORY_PERIODS,
    PERIOD_DAYS,
    compare_hours,
    compare_to_median,
    daily_series,
    median_daily_count,
)
from app.utils.port_zones import commercial_tanker_filter

LIVE_RECENCY = timedelta(hours=48)
NOT_INBOUND_STATUSES = ("arrived", "stale_eta", "for_orders", "unmapped")


async def vessels_in_port(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    query = select(Vessel).where(
        Vessel.current_port_id == port_id,
        Vessel.operational_state.in_(IN_PORT_STATES),
        Vessel.last_seen >= now - LIVE_RECENCY,
        commercial_tanker_filter(Vessel),
    )
    return list((await db.execute(query)).scalars().all())


async def vessels_inbound(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    """Ships not in any port whose resolved destination is this port."""
    query = (
        select(Vessel)
        .join(VesselSchedule, VesselSchedule.mmsi == Vessel.mmsi)
        .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
        .where(
            UnlocodePort.oil_port_id == port_id,
            VesselSchedule.schedule_status.notin_(NOT_INBOUND_STATUSES),
            or_(Vessel.operational_state.is_(None), Vessel.operational_state.notin_(IN_PORT_STATES)),
            Vessel.last_seen >= now - LIVE_RECENCY,
            commercial_tanker_filter(Vessel),
        )
    )
    return list((await db.execute(query)).scalars().all())


async def _daily_counts(db: AsyncSession, port_id: int, today: date) -> tuple[list, set[date], Optional[date]]:
    since = today - timedelta(days=COUNT_WINDOW_DAYS)
    tracked_since = (
        await db.execute(select(func.min(PortDailyStat.stat_date)).where(PortDailyStat.port_id == port_id))
    ).scalar()
    rows = (
        await db.execute(
            select(PortDailyStat.stat_date, PortDailyStat.berthed_count, PortDailyStat.anchored_waiting_count)
            .where(PortDailyStat.port_id == port_id, PortDailyStat.stat_date >= since)
        )
    ).all()
    blind_days = (
        await db.execute(
            select(DataCoverageDaily.stat_date)
            .where(DataCoverageDaily.stat_date >= since, DataCoverageDaily.status == "blind")
        )
    ).scalars().all()
    return rows, set(blind_days), tracked_since


async def _stay_samples(db: AsyncSession, port_id: int, since: datetime) -> list[tuple[datetime, float]]:
    """(departure, hours from arrival to departure) of finished port calls."""
    rows = (
        await db.execute(
            select(PortCall.arrival_time, PortCall.departure_time)
            .where(PortCall.port_id == port_id, PortCall.departure_time >= since)
        )
    ).all()
    return [(departure, (departure - arrival).total_seconds() / 3600.0) for arrival, departure in rows]


async def _wait_samples(db: AsyncSession, port_id: int, since: datetime) -> list[tuple[datetime, float]]:
    """(berth time, hours waited) of calls whose arrival was seen."""
    rows = (
        await db.execute(
            select(PortBerthing.berth_start, PortBerthing.wait_hours)
            .where(
                PortBerthing.port_id == port_id,
                PortBerthing.arrival_known,
                PortBerthing.berth_start >= since,
            )
        )
    ).all()
    return [(berth_start, wait_hours) for berth_start, wait_hours in rows]


async def port_figures(db: AsyncSession, port_id: int, in_port: list[Vessel], now: datetime) -> dict:
    today = now.astimezone(timezone.utc).date()
    rows, blind_days, tracked_since = await _daily_counts(db, port_id, today)
    berthed = {day: count for day, count, _ in rows}
    waiting = {day: count for day, _, count in rows}
    history_start = now - timedelta(days=PERIOD_DAYS * (HISTORY_PERIODS + 1))

    def live_count(state: str) -> int:
        return sum(1 for vessel in in_port if vessel.operational_state == state)

    stays = await _stay_samples(db, port_id, history_start)
    waits = await _wait_samples(db, port_id, history_start)

    return {
        "daily": daily_series(berthed, waiting, blind_days, tracked_since, stays, waits, today),
        "inside": compare_to_median(
            live_count("at_port"), median_daily_count(berthed, blind_days, tracked_since, today)
        ),
        "waiting": compare_to_median(
            live_count("anchored_waiting"), median_daily_count(waiting, blind_days, tracked_since, today)
        ),
        "time_in_port_hours": compare_hours(stays, now),
        "wait_hours": compare_hours(waits, now),
    }
