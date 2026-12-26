"""How many ships are usual at each port, to compare the ships there now with.

From `port_presence_daily`, so on the same basis as the live count: inland barges left out, each ship once. The counts
in `port_daily_stats` include barges and must not be compared with a live count.
"""

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataCoverageDaily, PortPresenceDaily
from app.types.port_presence import ShipsInPort, UsualShips
from app.utils.port_capacity import CAPACITY_WINDOW_DAYS, MIN_HISTORY_DAYS, derive_berth_capacity

AVERAGE_WINDOW_DAYS = 30
RECENT_DAYS = 7


def summarize_days(by_day: dict[date, ShipsInPort], today: date) -> UsualShips:
    """``by_day``: the known finished days of one port in the last 90 days."""
    month = [ships.inside for day, ships in by_day.items() if day >= today - timedelta(days=AVERAGE_WINDOW_DAYS)]
    week = [ships for day, ships in by_day.items() if day >= today - timedelta(days=RECENT_DAYS)]
    return UsualShips(
        days=len(by_day),
        average_inside=mean(month) if len(month) >= MIN_HISTORY_DAYS else None,
        berth_capacity=derive_berth_capacity([ships.inside for ships in by_day.values()]),
        most_ships=max((sum(ships) for ships in by_day.values()), default=None),
        recent_days=len(week),
        recent_inside=median(ships.inside for ships in week) if week else None,
        recent_waiting=median(ships.waiting for ships in week) if week else None,
    )


async def load_usual_ships(
    db: AsyncSession, today: date, port_ids: Optional[Iterable[int]] = None
) -> dict[int, UsualShips]:
    """``{port id: usual ships}``. A port with no known day is missing."""
    since = today - timedelta(days=CAPACITY_WINDOW_DAYS)
    blind_days = select(DataCoverageDaily.stat_date).where(DataCoverageDaily.status == "blind")
    query = select(
        PortPresenceDaily.port_id, PortPresenceDaily.stat_date, PortPresenceDaily.inside_avg, PortPresenceDaily.waiting_avg
    ).where(
        PortPresenceDaily.stat_date >= since,
        PortPresenceDaily.stat_date < today,
        PortPresenceDaily.stat_date.notin_(blind_days),
        PortPresenceDaily.inside_avg.isnot(None),
        PortPresenceDaily.waiting_avg.isnot(None),
    )
    if port_ids is not None:
        query = query.where(PortPresenceDaily.port_id.in_(list(port_ids)))
    by_port: dict[int, dict[date, ShipsInPort]] = defaultdict(dict)
    for port_id, day, inside, waiting in (await db.execute(query)).all():
        by_port[port_id][day] = ShipsInPort(inside, waiting)
    return {port_id: summarize_days(by_day, today) for port_id, by_day in by_port.items()}
