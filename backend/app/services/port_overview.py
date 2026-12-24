"""Ships tied to one port (inside, waiting, heading there) and its figures against the median."""

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataCoverageDaily,
    PortBerthing,
    PortCall,
    PortDailyStat,
    PortInboundDaily,
    Vessel,
)
from app.services.port_inbound import LIVE_RECENCY
from app.services.ship_records import is_latest_record
from app.utils.port_calls import IN_PORT_STATES
from app.utils.port_overview import (
    COUNT_WINDOW_DAYS,
    PERIOD_DAYS,
    compare_hours,
    compare_to_median,
    daily_series,
    median_daily_count,
    median_recorded_count,
)
from app.utils.port_zones import commercial_tanker_filter


async def vessels_in_port(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    query = select(Vessel).where(
        Vessel.current_port_id == port_id,
        Vessel.operational_state.in_(IN_PORT_STATES),
        Vessel.last_seen >= now - LIVE_RECENCY,
        commercial_tanker_filter(Vessel),
        is_latest_record(Vessel),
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


async def _inbound_by_day(db: AsyncSession, port_id: int, since: date) -> dict[date, int]:
    rows = (
        await db.execute(
            select(PortInboundDaily.stat_date, PortInboundDaily.inbound_count)
            .where(PortInboundDaily.port_id == port_id, PortInboundDaily.stat_date >= since)
        )
    ).all()
    return {day: count for day, count in rows}


async def port_figures(
    db: AsyncSession, port_id: int, in_port: list[Vessel], inbound_count: int, now: datetime
) -> dict:
    today = now.astimezone(timezone.utc).date()
    rows, blind_days, tracked_since = await _daily_counts(db, port_id, today)
    berthed = {day: count for day, count, _ in rows}
    waiting = {day: count for day, _, count in rows}
    inbound = await _inbound_by_day(db, port_id, today - timedelta(days=COUNT_WINDOW_DAYS))
    # Far enough back for the 7-day average of the graph's first day
    history_start = now - timedelta(days=COUNT_WINDOW_DAYS + PERIOD_DAYS)

    def live_count(state: str) -> int:
        return sum(1 for vessel in in_port if vessel.operational_state == state)

    stays = await _stay_samples(db, port_id, history_start)
    waits = await _wait_samples(db, port_id, history_start)

    live = {"inside": live_count("at_port"), "waiting": live_count("anchored_waiting"), "inbound": inbound_count}

    return {
        "daily": daily_series(berthed, waiting, inbound, blind_days, tracked_since, stays, waits, today, live),
        "inside": compare_to_median(live["inside"], median_daily_count(berthed, blind_days, tracked_since, today)),
        "waiting": compare_to_median(live["waiting"], median_daily_count(waiting, blind_days, tracked_since, today)),
        "inbound": compare_to_median(inbound_count, median_recorded_count(inbound, blind_days, today)),
        "time_in_port_hours": compare_hours(stays, blind_days, now),
        "wait_hours": compare_hours(waits, blind_days, now),
    }
