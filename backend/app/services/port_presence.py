"""Average number of ships at berth and at anchor at each port, per finished UTC day.

Worked out from `vessel_state_history`: every stay counts for the part of the day that the ship was there.

- A ship counts once, also on days before its MMSI changed: a replaced record stands for the ship as long as
  no newer record of it is in a port.
- The same history also gives the count at midnight. Where that does not agree with the count stored at the time
  (`port_daily_stats`), for example because the areas of the port were changed later, the day is stored as unknown.
- Days on which the tracker was blind are stored too. Readers leave them out (`data_coverage_daily`).
"""

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import Float, case, cast, extract, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import PortDailyStat, PortPresenceDaily, Vessel, VesselStateHistory
from app.services.data_checks.runner import busy_reason
from app.services.vessel_state_classifier import DARK_AGE_HOURS
from app.types.port_presence import PortDay, StoredCounts
from app.utils.port_calls import BERTHED_STATE, IN_PORT_STATES
from app.utils.port_overview import COUNT_WINDOW_DAYS, counts_agree
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 30 * 60
# Until the replaced ship records are marked after a deploy
STARTUP_DELAY_SECONDS = 4 * 60
PAUSE_BETWEEN_DAYS_SECONDS = 5
STATEMENT_TIMEOUT = "60s"
_DAY_SECONDS = 24 * 3600.0
_MAX_LOGGED = 20


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), timezone.utc)


def _ships_by_port_query(day: date):
    """Per port and state: the average number of ships over the day, and the number at its end."""
    day_start, day_end = _midnight(day), _midnight(day + timedelta(days=1))
    # A state is closed once the ship is silent for 6 hours. One that was left open by a stop of the tracker ends too
    left_at = func.coalesce(VesselStateHistory.ended_at, Vessel.last_seen + timedelta(hours=DARK_AGE_HOURS))
    stays = (
        select(
            func.coalesce(Vessel.superseded_by_mmsi, Vessel.mmsi).label("ship"),
            VesselStateHistory.port_id,
            VesselStateHistory.state,
            VesselStateHistory.started_at,
            func.greatest(VesselStateHistory.started_at, day_start).label("since"),
            func.least(left_at, day_end).label("until"),
        )
        .join(Vessel, Vessel.mmsi == VesselStateHistory.mmsi)
        .where(
            VesselStateHistory.state.in_(IN_PORT_STATES),
            VesselStateHistory.port_id.isnot(None),
            VesselStateHistory.started_at < day_end,
            or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at > day_start),
            left_at > day_start,
            commercial_tanker_filter(Vessel),
        )
        .subquery()
    )
    # Two records of one ship: the older stay ends where the next one begins
    next_since = func.lead(stays.c.since).over(
        partition_by=stays.c.ship, order_by=(stays.c.since, stays.c.started_at)
    )
    single = select(
        stays.c.port_id, stays.c.state, stays.c.since, func.least(stays.c.until, next_since).label("until")
    ).subquery()
    seconds = cast(extract("epoch", single.c.until - single.c.since), Float)
    return select(
        single.c.port_id,
        single.c.state,
        (func.sum(func.greatest(seconds, 0.0)) / _DAY_SECONDS).label("average"),
        func.sum(case((single.c.until >= day_end, 1), else_=0)).label("at_midnight"),
    ).group_by(single.c.port_id, single.c.state)


async def _stored_counts(session: AsyncSession, day: date) -> dict[int, StoredCounts]:
    """The counts stored at midnight, for every port that was followed the whole day. No row then: empty."""
    followed = select(PortDailyStat.port_id).group_by(PortDailyStat.port_id).having(
        func.min(PortDailyStat.stat_date) < day
    )
    port_ids = (await session.execute(followed)).scalars().all()
    query = select(PortDailyStat.port_id, PortDailyStat.berthed_count, PortDailyStat.anchored_waiting_count).where(
        PortDailyStat.stat_date == day
    )
    rows = {port_id: StoredCounts(berthed, waiting) for port_id, berthed, waiting in (await session.execute(query))}
    return {port_id: rows.get(port_id, StoredCounts(0, 0)) for port_id in port_ids}


def judge_port_days(ships: Iterable, stored: dict[int, StoredCounts]) -> list[PortDay]:
    """One result per followed port. ``ships``: rows of `_ships_by_port_query`."""
    worked_out = {(row.port_id, row.state): row for row in ships}

    def figures(port_id: int, state: str) -> tuple[float, int]:
        row = worked_out.get((port_id, state))
        return (float(row.average), int(row.at_midnight)) if row else (0.0, 0)

    results = []
    for port_id, midnight in sorted(stored.items()):
        inside, inside_at_midnight = figures(port_id, BERTHED_STATE)
        waiting, waiting_at_midnight = figures(port_id, "anchored_waiting")
        sure = counts_agree(inside_at_midnight, midnight.inside) and counts_agree(
            waiting_at_midnight, midnight.waiting
        )
        results.append(PortDay(
            port_id=port_id,
            inside_avg=round(inside, 2) if sure else None,
            waiting_avg=round(waiting, 2) if sure else None,
            at_midnight=StoredCounts(inside_at_midnight, waiting_at_midnight),
            stored=midnight,
        ))
    return results


def _log_day(day: date, results: list[PortDay], seconds: float) -> None:
    unsure = [result for result in results if result.inside_avg is None]
    ports = ", ".join(
        f"{r.port_id} ({r.at_midnight.inside}+{r.at_midnight.waiting}, stored {r.stored.inside}+{r.stored.waiting})"
        for r in unsure[:_MAX_LOGGED]
    )
    difference = sum(
        abs(r.at_midnight.inside - r.stored.inside) + abs(r.at_midnight.waiting - r.stored.waiting) for r in results
    )
    logger.info(
        f"Ships per port on {day} in {seconds:.1f}s: {len(results)} ports, {difference} ships differ from the counts "
        f"stored at midnight, {len(unsure)} ports unknown{': ' + ports if ports else ''}"
    )


async def record_port_day(session: AsyncSession, day: date) -> list[PortDay]:
    """Work out and store one finished UTC day."""
    started = time.monotonic()
    await session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    stored = await _stored_counts(session, day)
    results = judge_port_days((await session.execute(_ships_by_port_query(day))).all(), stored)
    if results:
        now = datetime.now(timezone.utc)
        stmt = pg_insert(PortPresenceDaily).values([
            {"port_id": r.port_id, "stat_date": day, "inside_avg": r.inside_avg, "waiting_avg": r.waiting_avg,
             "updated_at": now}
            for r in results
        ])
        await session.execute(stmt.on_conflict_do_update(
            index_elements=["port_id", "stat_date"],
            set_={name: getattr(stmt.excluded, name) for name in ("inside_avg", "waiting_avg", "updated_at")},
        ))
    await session.commit()
    _log_day(day, results, time.monotonic() - started)
    return results


async def missing_days(session: AsyncSession, today: date) -> list[date]:
    """Finished days of the graph that are not stored yet, newest first. The history must cover the whole day."""
    history_start = (await session.execute(select(func.min(VesselStateHistory.started_at)))).scalar()
    if history_start is None:
        return []
    first = max(today - timedelta(days=COUNT_WINDOW_DAYS), history_start.astimezone(timezone.utc).date() + timedelta(days=1))
    query = select(PortPresenceDaily.stat_date).where(PortPresenceDaily.stat_date >= first).distinct()
    stored = set((await session.execute(query)).scalars().all())
    days = (today - timedelta(days=age) for age in range(1, (today - first).days + 1))
    return [day for day in days if day not in stored]


class PortPresenceRecorder:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.record_missing_days()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Recording the ships per port and day failed")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def record_missing_days(self) -> int:
        """Store the days that are missing, one at a time. The rest waits for the next round when the server is busy."""
        async with async_session() as session:
            days = await missing_days(session, datetime.now(timezone.utc).date())
        for done, day in enumerate(days):
            if reason := busy_reason():
                logger.info(f"Ships per port: {len(days) - done} days wait, {reason}")
                return done
            async with async_session() as session:
                await record_port_day(session, day)
            await asyncio.sleep(PAUSE_BETWEEN_DAYS_SECONDS)
        return len(days)
