"""Ships and waits at ports per UTC day, for the charts of the Ports page.

Finished days come from `port_presence_daily`: the average over the day, on the same basis as the live count (river
barges left out, each ship once). The last day is not a full one: it holds the ships there now. An unknown day has no row,
and neither has today at a port that we do not hear.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Iterable, Optional

from sqlalchemy import and_, case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataCoverageDaily, PortPresenceDaily, Vessel
from app.services.port_reception import LIVE_RECENCY, silent_ports_now
from app.services.ship_records import is_latest_record
from app.types.port_presence import LIVE, PortDayShips, WorldDay
from app.utils.port_calls import BERTHED_STATE, IN_PORT_STATES
from app.utils.port_status import LONG_STAY_HOURS
from app.utils.port_zones import commercial_tanker_filter

# Worldwide totals: only ports known on most days, and only days on which those ports are nearly all known.
# Otherwise a port that we cannot hear for a day would look like ships that left
MIN_SHARE_OF_DAYS = 0.8
MIN_SHARE_OF_SHIPS = 0.95


def is_in_port_now(now: datetime):
    """SQLAlchemy WHERE predicate: the ships that count as being at a port now."""
    return and_(
        Vessel.operational_state.in_(IN_PORT_STATES),
        Vessel.last_seen >= now - LIVE_RECENCY,
        commercial_tanker_filter(Vessel),
        is_latest_record(Vessel),
    )


def typical_wait(hours: list[float]) -> Optional[float]:
    """Median of the ships that wait less than a week; of all of them when there is no such ship."""
    waits = [h for h in hours if h < LONG_STAY_HOURS] or hours
    return round(median(waits), 1) if waits else None


async def _load_finished_days(
    db: AsyncSession, since: date, today: date, port_ids: Optional[Iterable[int]]
) -> list[PortDayShips]:
    blind_days = select(DataCoverageDaily.stat_date).where(DataCoverageDaily.status == "blind")
    query = select(
        PortPresenceDaily.port_id, PortPresenceDaily.stat_date, PortPresenceDaily.inside_avg, PortPresenceDaily.waiting_avg,
        PortPresenceDaily.avg_wait_hours, PortPresenceDaily.median_wait_hours, PortPresenceDaily.data_source,
    ).where(
        PortPresenceDaily.stat_date >= since,
        PortPresenceDaily.stat_date < today,
        PortPresenceDaily.stat_date.notin_(blind_days),
        PortPresenceDaily.inside_avg.isnot(None),
        PortPresenceDaily.waiting_avg.isnot(None),
    ).order_by(PortPresenceDaily.stat_date, PortPresenceDaily.port_id)
    if port_ids is not None:
        query = query.where(PortPresenceDaily.port_id.in_(list(port_ids)))
    return [PortDayShips(*row) for row in (await db.execute(query)).all()]


async def _load_now(db: AsyncSession, now: datetime, port_ids: Optional[Iterable[int]]) -> dict[int, PortDayShips]:
    query = select(
        Vessel.current_port_id, Vessel.operational_state, case((Vessel.lying_since_known, Vessel.lying_since))
    ).where(
        Vessel.current_port_id.isnot(None), is_in_port_now(now)
    )
    if port_ids is not None:
        query = query.where(Vessel.current_port_id.in_(list(port_ids)))
    inside: dict[int, int] = defaultdict(int)
    waiting: dict[int, list[Optional[datetime]]] = defaultdict(list)
    for port_id, state, since in (await db.execute(query)).all():
        if state == BERTHED_STATE:
            inside[port_id] += 1
        else:
            waiting[port_id].append(since)
    today = now.astimezone(timezone.utc).date()
    ports = {}
    for port_id in inside.keys() | waiting.keys():
        hours = [max(0.0, (now - since).total_seconds() / 3600.0) for since in waiting[port_id] if since is not None]
        ports[port_id] = PortDayShips(
            port_id, today, inside[port_id], len(waiting[port_id]),
            round(mean(hours), 1) if hours else None, typical_wait(hours), LIVE,
        )
    return ports


async def load_port_days(
    db: AsyncSession, since: date, now: datetime, port_ids: Optional[Iterable[int]] = None
) -> list[PortDayShips]:
    """Known finished days from ``since`` on, then the ships now, of ``port_ids`` or of all ports."""
    today = now.astimezone(timezone.utc).date()
    finished = await _load_finished_days(db, since, today, port_ids)
    live = await _load_now(db, now, port_ids)
    without_ships = {day.port_id for day in finished} - live.keys()
    empty = without_ships - await silent_ports_now(db, without_ships, now)
    ports = sorted(live.keys() | empty)
    return finished + [live.get(port_id, PortDayShips(port_id, today, 0, 0, None, None, LIVE)) for port_id in ports]


def add_up_world(rows: list[PortDayShips]) -> list[WorldDay]:
    """Ships at the ports that were known on most days, for every day from the first to the last."""
    if not rows:
        return []
    first, last = min(row.day for row in rows), max(row.day for row in rows)
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    by_port: dict[int, dict[date, PortDayShips]] = defaultdict(dict)
    for row in rows:
        by_port[row.port_id][row.day] = row
    finished_days = len(days) - 1
    usual = {
        port_id: mean(row.inside + row.waiting for row in known.values())
        for port_id, known in by_port.items()
        if len(known.keys() - {last}) >= MIN_SHARE_OF_DAYS * finished_days
    }
    return [_add_up_day(day, [by_port[port_id][day] for port_id in usual if day in by_port[port_id]], usual) for day in days]


def _add_up_day(day: date, rows: list[PortDayShips], usual: dict[int, float]) -> WorldDay:
    if not rows or sum(usual[row.port_id] for row in rows) < MIN_SHARE_OF_SHIPS * sum(usual.values()):
        return WorldDay(day, None, None, len(rows), None)
    waits = [row.median_wait_hours for row in rows if row.waiting and row.median_wait_hours is not None]
    return WorldDay(
        day, round(sum(row.inside for row in rows), 1), round(sum(row.waiting for row in rows), 1), len(rows),
        round(median(waits), 1) if waits else None,
    )
