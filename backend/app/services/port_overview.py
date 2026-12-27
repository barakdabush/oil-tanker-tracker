"""Ships tied to one port (inside, waiting, heading there) and its figures against the median."""

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataCoverageDaily,
    PortInboundDaily,
    PortPresenceDaily,
    PortStay,
    Vessel,
)
from app.services.port_days import is_in_port_now
from app.services.port_inbound import has_destination_code
from app.services.port_reception import silent_ports_now
from app.services.ship_records import of_shown_ship
from app.utils.port_overview import (
    COUNT_WINDOW_DAYS,
    PERIOD_DAYS,
    average_of_runs,
    compare_hours,
    compare_to_median,
    daily_series,
    median_of_days,
)


async def vessels_in_port(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    query = select(Vessel).where(
        Vessel.current_port_id == port_id, is_in_port_now(now)
    )
    return list((await db.execute(query)).scalars().all())


async def _blind_days(db: AsyncSession, since: date) -> set[date]:
    query = select(DataCoverageDaily.stat_date).where(
        DataCoverageDaily.stat_date >= since, DataCoverageDaily.status == "blind"
    )
    return set((await db.execute(query)).scalars().all())


async def _ships_in_port_by_day(
    db: AsyncSession, port_id: int, since: date
) -> tuple[dict[date, Optional[float]], dict[date, Optional[float]]]:
    """Average number of ships (inside, waiting) by finished UTC day."""
    query = select(PortPresenceDaily.stat_date, PortPresenceDaily.inside_avg, PortPresenceDaily.waiting_avg).where(
        PortPresenceDaily.port_id == port_id, PortPresenceDaily.stat_date >= since
    )
    rows = (await db.execute(query)).all()
    return {day: inside for day, inside, _ in rows}, {day: waiting for day, _, waiting in rows}


async def _stay_samples(db: AsyncSession, port_id: int, since: datetime) -> list[tuple[datetime, float]]:
    """(departure, hours from arrival to departure) of finished visits whose both ends were heard."""
    rows = (
        await db.execute(
            select(PortStay.arrival_time, PortStay.departure_time).where(
                PortStay.port_id == port_id,
                PortStay.departure_time >= since,
                PortStay.arrival_known,
                PortStay.departure_known,
                of_shown_ship(PortStay.mmsi),
            )
        )
    ).all()
    return [(departure, (departure - arrival).total_seconds() / 3600.0) for arrival, departure in rows]


async def _wait_samples(db: AsyncSession, port_id: int, since: datetime) -> list[tuple[datetime, float]]:
    """(berth time, hours waited) of visits whose arrival and berth were heard."""
    rows = (
        await db.execute(
            select(PortStay.berth_start, PortStay.wait_hours)
            .where(
                PortStay.port_id == port_id,
                PortStay.wait_known,
                PortStay.berth_start >= since,
                of_shown_ship(PortStay.mmsi),
            )
        )
    ).all()
    return [(berth_start, wait_hours) for berth_start, wait_hours in rows]


async def _inbound_by_day(db: AsyncSession, port_id: int, since: date) -> dict[date, Optional[float]]:
    query = select(PortInboundDaily.stat_date, PortInboundDaily.inbound_sum, PortInboundDaily.run_count).where(
        PortInboundDaily.port_id == port_id, PortInboundDaily.stat_date >= since
    )
    return {day: average_of_runs(total, runs) for day, total, runs in (await db.execute(query)).all()}


async def port_figures(
    db: AsyncSession, port_id: int, in_port: list[Vessel], inbound_count: int, now: datetime
) -> dict:
    today = now.astimezone(timezone.utc).date()
    since = today - timedelta(days=COUNT_WINDOW_DAYS)
    blind_days = await _blind_days(db, since)
    inside, waiting = await _ships_in_port_by_day(db, port_id, since)
    inbound = await _inbound_by_day(db, port_id, since)
    # Far enough back for the 7-day average of the graph's first day
    history_start = now - timedelta(days=COUNT_WINDOW_DAYS + PERIOD_DAYS)

    unheard = not in_port and bool(await silent_ports_now(db, [port_id], now))

    def live_count(state: str) -> Optional[int]:
        return None if unheard else sum(1 for vessel in in_port if vessel.operational_state == state)

    stays = await _stay_samples(db, port_id, history_start)
    waits = await _wait_samples(db, port_id, history_start)

    live = {
        "inside": live_count("at_port"),
        "waiting": live_count("anchored_waiting"),
        "inbound": inbound_count if inbound_count or not unheard and await has_destination_code(db, port_id) else None,
    }
    by_day = {"inside": inside, "waiting": waiting, "inbound": inbound}

    return {
        "daily": daily_series(inside, waiting, inbound, blind_days, stays, waits, today, live),
        **{key: compare_to_median(live[key], median_of_days(by_day[key], blind_days, today)) for key in live},
        "time_in_port_hours": compare_hours(stays, blind_days, now),
        "wait_hours": compare_hours(waits, blind_days, now),
    }
