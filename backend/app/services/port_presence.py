"""Average number of ships at berth and at anchor at each port, per finished UTC day.

1. From `vessel_state_history`: every stay counts for the part of the day that the ship was there. The same history
   gives the count at midnight, which must agree with the one stored at the time (`port_daily_stats`). A silence in which
   the ship did not leave the port counts too (`port_stay_tracker`), but not at midnight, as the stored count lacks it.
2. Where it does not agree, and on days before the port areas were last changed, the stored positions are replayed with
   the areas of today at eight moments of the day (`port_stats_backfill`). A replayed day is used only if it agrees with
   the history at the ports where the history is sure.
3. Otherwise the day is stored as unknown.

A day on which many ships of a port went silent is unknown whatever the source: a low number would only show that we
could not hear them. Inland barges are left out, as in the live count. `port_daily_stats` includes them, so the check
at midnight does too.

A port with 0 ships all day is unknown too when no ship at all was heard near it (`port_reception`).

A ship counts once, also on days before its MMSI changed: a replaced record stands for the ship as long as no newer
record of it is in a port. Blind days are stored too, and readers leave them out (`data_coverage_daily`).

A ship can turn out to have stayed until 48 hours after a day, so the last days are worked out again until then.
"""

import asyncio
import logging
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import Float, and_, case, cast, delete, extract, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.database import async_session
from app.models import PortDailyStat, PortPresenceDaily, Vessel, VesselStateHistory
from app.services.data_checks.runner import busy_reason
from app.services.port_reception import LIVE_RECENCY, silent_ports_before
from app.services.port_stay_tracker import stays_are_ready
from app.services.port_stats_backfill import count_ships_at, load_zones
from app.services.vessel_state_classifier import DARK_AGE_HOURS
from app.types.port_presence import HISTORY, REPLAY, UNKNOWN, PortDay, PortHistory, ShipsInPort
from app.utils.port_calls import BERTHED_STATE, IN_PORT_STATES, SILENT_STATES
from app.utils.port_overview import COUNT_WINDOW_DAYS, MIN_COUNT_DAYS, counts_agree
from app.utils.port_status import LONG_STAY_HOURS
from app.utils.port_zones import SHOWN_SHIPS_RULE, commercial_tanker_filter

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 30 * 60
# Until the replaced ship records are marked after a deploy
STARTUP_DELAY_SECONDS = 4 * 60
PAUSE_BETWEEN_DAYS_SECONDS = 5
STATEMENT_TIMEOUT = "60s"
# The last change of the port areas (migration add_oil_terminal_zone_polygons)
AREAS_CHANGED_ON = date(2026, 12, 18)
# The big ports got mapped areas in the evening of 3 December. Before, everything within 25 km counted, and ports that
# were added that evening had 0 ships. A replay cannot help: that wrong history is what it would be judged by
FIRST_DAY = date(2026, 12, 4)
# Raise it when a change of this file gives other values: all days are then worked out again
CALCULATION = 3  # 3: ships that lay in the port in a silence count
# A day can change until then, see above. Until it is that old it is done again twice a day
DAY_IS_FINAL_AFTER = timedelta(hours=50)
REDO_EVERY = timedelta(hours=12)
REPLAYS_PER_DAY = 8
MAX_REPLAY_ERROR = 0.15
MIN_SHIPS_TO_JUDGE_REPLAY = 50
# On 25 December 2026 the silent share was at most 16% at the ports we hear well, and 25% or more at the others
MAX_SILENT_SHARE = 0.2
WAITING_STATE = "anchored_waiting"
_EMPTY = ShipsInPort(0, 0)
_DAY_SECONDS = 24 * 3600.0
_MAX_LOGGED = 10


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), timezone.utc)


def _average_of_commercial(seconds, commercial):
    return (func.sum(case((commercial, func.greatest(seconds, 0.0)), else_=0.0)) / _DAY_SECONDS).label("average")


def _ships_by_port_query(day: date):
    """Per port and state: the average number of ships over the day, and the number at its end with inland barges."""
    day_start, day_end = _midnight(day), _midnight(day + timedelta(days=1))
    # A state is closed once the ship is silent for 6 hours. One that was left open by a stop of the tracker ends too
    left_at = func.coalesce(VesselStateHistory.ended_at, Vessel.last_seen + timedelta(hours=DARK_AGE_HOURS))
    stays = (
        select(
            func.coalesce(Vessel.superseded_by_mmsi, Vessel.mmsi).label("ship"),
            func.coalesce(VesselStateHistory.lying_port_id, VesselStateHistory.port_id).label("port_id"),
            func.coalesce(VesselStateHistory.lying_state, VesselStateHistory.state).label("state"),
            VesselStateHistory.started_at,
            VesselStateHistory.lying_port_id.is_(None).label("heard"),
            case((VesselStateHistory.lying_since_known, VesselStateHistory.lying_since)).label("lying_since"),
            commercial_tanker_filter(Vessel).label("commercial"),
            func.greatest(VesselStateHistory.started_at, day_start).label("since"),
            func.least(left_at, day_end).label("until"),
        )
        .join(Vessel, Vessel.mmsi == VesselStateHistory.mmsi)
        .where(
            or_(
                and_(VesselStateHistory.state.in_(IN_PORT_STATES), VesselStateHistory.port_id.isnot(None)),
                VesselStateHistory.lying_port_id.isnot(None),
            ),
            VesselStateHistory.started_at < day_end,
            or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at > day_start),
            left_at > day_start,
        )
        .subquery()
    )
    # Two records of one ship: the older stay ends where the next one begins
    next_since = func.lead(stays.c.since).over(
        partition_by=stays.c.ship, order_by=(stays.c.since, stays.c.started_at)
    )
    single = select(
        stays.c.port_id, stays.c.state, stays.c.commercial, stays.c.heard, stays.c.since, stays.c.lying_since,
        func.least(stays.c.until, next_since).label("until"),
    ).subquery()
    seconds = cast(extract("epoch", single.c.until - single.c.since), Float)
    hours_so_far = cast(extract("epoch", day_end - single.c.lying_since), Float) / 3600.0
    there_at_the_end = and_(single.c.until >= day_end, single.c.commercial)
    median_hours = func.percentile_cont(0.5).within_group(hours_so_far)
    return select(
        single.c.port_id,
        single.c.state,
        _average_of_commercial(seconds, single.c.commercial),
        func.sum(case((and_(single.c.until >= day_end, single.c.heard), 1), else_=0)).label("at_midnight"),
        func.avg(hours_so_far).filter(there_at_the_end).label("avg_hours"),
        # As in the live figures: ships that lie there for a week or longer are parked, not in the queue
        func.coalesce(
            median_hours.filter(and_(there_at_the_end, hours_so_far < LONG_STAY_HOURS)), median_hours.filter(there_at_the_end)
        ).label("median_hours"),
    ).group_by(single.c.port_id, single.c.state)


def _silent_ships_by_port_query(day: date):
    """Per port: the ships whose stay ended because they went silent, until they are heard again, at most 48 hours.

    Not those that turned out to have stayed: they count as ships in the port.
    """
    day_start, day_end = _midnight(day), _midnight(day + timedelta(days=1))
    lay_there = aliased(VesselStateHistory)
    stayed = select(lay_there.id).where(
        lay_there.mmsi == VesselStateHistory.mmsi,
        lay_there.started_at == VesselStateHistory.ended_at,
        lay_there.lying_port_id.isnot(None),
        lay_there.mmsi == Vessel.mmsi,
    ).exists()
    ended = (
        select(
            VesselStateHistory.mmsi,
            func.coalesce(Vessel.superseded_by_mmsi, Vessel.mmsi).label("ship"),
            VesselStateHistory.port_id,
            VesselStateHistory.ended_at,
            commercial_tanker_filter(Vessel).label("commercial"),
        )
        .join(Vessel, Vessel.mmsi == VesselStateHistory.mmsi)
        .where(
            VesselStateHistory.state.in_(IN_PORT_STATES),
            VesselStateHistory.port_id.isnot(None),
            VesselStateHistory.ended_at > day_start - LIVE_RECENCY,
            VesselStateHistory.ended_at < day_end,
            ~stayed,
        )
        .subquery()
    )
    later = aliased(VesselStateHistory)
    heard_again = (
        select(func.min(func.greatest(later.started_at, ended.c.ended_at)))
        .where(
            or_(later.mmsi == ended.c.mmsi, later.mmsi == ended.c.ship),
            later.state.notin_(SILENT_STATES),
            or_(later.ended_at.is_(None), later.ended_at > ended.c.ended_at),
        )
        .correlate(ended)
        .scalar_subquery()
    )
    silences = select(
        ended.c.port_id,
        ended.c.commercial,
        func.greatest(ended.c.ended_at, day_start).label("since"),
        func.least(heard_again, ended.c.ended_at + LIVE_RECENCY, day_end).label("until"),
    ).subquery()
    seconds = cast(extract("epoch", silences.c.until - silences.c.since), Float)
    return select(
        silences.c.port_id,
        _average_of_commercial(seconds, silences.c.commercial),
        func.sum(case((silences.c.until >= day_end, 1), else_=0)).label("at_midnight"),
    ).group_by(silences.c.port_id)


async def _stored_counts(session: AsyncSession, day: date) -> dict[int, ShipsInPort]:
    """The counts stored at midnight, for every port that was followed the whole day. No row then: empty."""
    followed = select(PortDailyStat.port_id).group_by(PortDailyStat.port_id).having(
        func.min(PortDailyStat.stat_date) < day
    )
    port_ids = (await session.execute(followed)).scalars().all()
    query = select(PortDailyStat.port_id, PortDailyStat.berthed_count, PortDailyStat.anchored_waiting_count).where(
        PortDailyStat.stat_date == day
    )
    rows = {port_id: ShipsInPort(berthed, waiting) for port_id, berthed, waiting in (await session.execute(query))}
    return {port_id: rows.get(port_id, _EMPTY) for port_id in port_ids}


def _agree(first: ShipsInPort, second: ShipsInPort) -> bool:
    return counts_agree(first.inside, second.inside) and counts_agree(first.waiting, second.waiting)


def _silent_share(port: PortHistory) -> float:
    ships = sum(port.average) + port.silent_average
    return port.silent_average / ships if ships else 0.0


def _heard_too_little(port: PortHistory) -> bool:
    """Whether so many ships went silent in the port that its number would be too low."""
    return _silent_share(port) > MAX_SILENT_SHARE or port.silent_at_midnight > sum(port.at_midnight)


def _is_sure(port: PortHistory) -> bool:
    return _agree(port.at_midnight, port.stored) and not _heard_too_little(port)


def _silent_shares(history: dict[int, PortHistory]) -> str:
    """The ports near or over the limit, highest share first: "35 62%*, 9 14%"."""
    shown = [
        (_silent_share(port), port_id, _heard_too_little(port)) for port_id, port in history.items()
        if _heard_too_little(port) or _silent_share(port) >= MAX_SILENT_SHARE / 2
    ]
    return ", ".join(f"{port_id} {share:.0%}{'*' if unknown else ''}" for share, port_id, unknown in sorted(shown, reverse=True))


async def _load_history(session: AsyncSession, day: date) -> dict[int, PortHistory]:
    stored = await _stored_counts(session, day)
    rows = {(row.port_id, row.state): row for row in (await session.execute(_ships_by_port_query(day))).all()}
    silent = {row.port_id: row for row in (await session.execute(_silent_ships_by_port_query(day))).all()}

    def ships(port_id: int, figure: str) -> ShipsInPort:
        values = (getattr(rows.get((port_id, state)), figure, 0) for state in (BERTHED_STATE, WAITING_STATE))
        return ShipsInPort(*(round(float(value), 2) for value in values))

    def wait(port_id: int, figure: str) -> Optional[float]:
        hours = getattr(rows.get((port_id, WAITING_STATE)), figure, None)
        return None if hours is None else round(float(hours), 1)

    return {
        port_id: PortHistory(
            ships(port_id, "average"),
            ships(port_id, "at_midnight"),
            at_midnight,
            float(getattr(silent.get(port_id), "average", 0)),
            int(getattr(silent.get(port_id), "at_midnight", 0)),
            wait(port_id, "avg_hours"),
            wait(port_id, "median_hours"),
        )
        for port_id, at_midnight in sorted(stored.items())
    }


async def replay_averages(session: AsyncSession, day: date) -> dict[int, ShipsInPort]:
    """Average of the ships at eight moments of the day, each in the middle of 3 hours. No entry: no ships."""
    zones = await load_zones(session)
    total: Counter = Counter()
    for number in range(REPLAYS_PER_DAY):
        moment = _midnight(day) + timedelta(hours=24 / REPLAYS_PER_DAY * (number + 0.5))
        total += await count_ships_at(session, zones, moment)
    return {
        port_id: ShipsInPort(*(
            round(total[(port_id, state)] / REPLAYS_PER_DAY, 2) for state in (BERTHED_STATE, WAITING_STATE)
        ))
        for port_id in {port_id for port_id, _ in total}
    }


def replay_error(history: dict[int, PortHistory], replayed: dict[int, ShipsInPort]) -> Optional[float]:
    """How far the replay is from the history, as a share of the ships, at the ports where the history is sure.

    None: too few ships to tell.
    """
    sure = {port_id: h.average for port_id, h in history.items() if _is_sure(h)}
    ships = sum(sum(average) for average in sure.values())
    if ships < MIN_SHIPS_TO_JUDGE_REPLAY:
        return None
    difference = sum(
        abs(ours - theirs)
        for port_id, average in sure.items()
        for ours, theirs in zip(average, replayed.get(port_id, _EMPTY))
    )
    return difference / ships


def choose_source(
    history: dict[int, PortHistory], replayed: Optional[dict[int, ShipsInPort]], areas_changed_later: bool
) -> list[PortDay]:
    """The best known average of every port. ``replayed``: None when there is no replay that can be trusted."""
    results = []
    for port_id, port in history.items():
        if _heard_too_little(port):
            results.append(PortDay(port_id, None, UNKNOWN))
            continue
        sure = _is_sure(port)
        again = None if replayed is None else replayed.get(port_id, _EMPTY)
        # Both counts of that time can agree and still be of an area that was changed later
        if again is not None and (not sure or (areas_changed_later and not _agree(port.average, again))):
            results.append(PortDay(port_id, again, REPLAY))
        elif sure:
            results.append(PortDay(port_id, port.average, HISTORY, port.avg_wait_hours, port.median_wait_hours))
        else:
            results.append(PortDay(port_id, None, UNKNOWN))
    return results


async def _replay_if_it_can_be_trusted(
    session: AsyncSession, day: date, history: dict[int, PortHistory]
) -> Optional[dict[int, ShipsInPort]]:
    try:
        async with session.begin_nested():
            replayed = await replay_averages(session, day)
    except DBAPIError as error:
        logger.warning(f"Ships per port on {day}: the replay failed, {type(error.orig).__name__}")
        return None
    error = replay_error(history, replayed)
    trusted = error is not None and error <= MAX_REPLAY_ERROR
    logger.info(
        f"Ships per port on {day}: the replay differs from the history by "
        f"{'an unknown share' if error is None else f'{error:.0%}'} of the ships, {'used' if trusted else 'not used'}"
    )
    return replayed if trusted else None


async def _without_false_zeros(session: AsyncSession, day: date, results: list[PortDay]) -> list[PortDay]:
    """A port without ships is unknown when we heard no ship near it, or when that cannot be checked."""
    empty = {r.port_id for r in results if r.average is not None and not any(r.average)}
    try:
        async with session.begin_nested():
            silent = await silent_ports_before(session, empty, _midnight(day + timedelta(days=1)))
    except DBAPIError as error:
        logger.warning(f"Ships per port on {day}: the check for ships near empty ports failed, {type(error.orig).__name__}")
        silent = empty
    logger.info(f"Ships per port on {day}: {len(empty)} ports without ships, {len(silent)} of them unknown: {sorted(silent)}")
    return [PortDay(r.port_id, None, UNKNOWN) if r.port_id in silent else r for r in results]


async def record_port_day(session: AsyncSession, day: date) -> list[PortDay]:
    """Work out and store one finished UTC day."""
    started = time.monotonic()
    await session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    history = await _load_history(session, day)
    unsure = {port_id: h for port_id, h in history.items() if not _agree(h.at_midnight, h.stored)}
    areas_changed_later = day <= AREAS_CHANGED_ON
    replayed = None
    silent = {port_id for port_id, h in history.items() if _heard_too_little(h)}
    if unsure.keys() - silent or (areas_changed_later and history):
        replayed = await _replay_if_it_can_be_trusted(session, day, history)
    results = await _without_false_zeros(session, day, choose_source(history, replayed, areas_changed_later))
    if results:
        now = datetime.now(timezone.utc)
        stmt = pg_insert(PortPresenceDaily).values([
            {"port_id": r.port_id, "stat_date": day, "inside_avg": r.average and r.average.inside,
             "waiting_avg": r.average and r.average.waiting, "data_source": r.source,
             "avg_wait_hours": r.avg_wait_hours, "median_wait_hours": r.median_wait_hours,
             "shown_ships_rule": SHOWN_SHIPS_RULE, "calculation": CALCULATION, "updated_at": now}
            for r in results
        ])
        columns = ("inside_avg", "waiting_avg", "avg_wait_hours", "median_wait_hours", "data_source", "shown_ships_rule",
                   "calculation", "updated_at")
        await session.execute(stmt.on_conflict_do_update(
            index_elements=["port_id", "stat_date"], set_={name: getattr(stmt.excluded, name) for name in columns},
        ))
    await session.commit()
    examples = ", ".join(
        f"port {port_id}: {h.at_midnight.inside:.0f}+{h.at_midnight.waiting:.0f}, "
        f"stored {h.stored.inside:.0f}+{h.stored.waiting:.0f}"
        for port_id, h in list(unsure.items())[:_MAX_LOGGED]
    )
    logger.info(
        f"Ships per port on {day} in {time.monotonic() - started:.1f}s: {_count_sources(r.source for r in results)}. "
        f"History against the count at midnight: {len(unsure)} of {len(history)} ports differ"
        f"{f' ({examples})' if examples else ''}. Silent share (*: unknown): {_silent_shares(history)}"
    )
    return results


def _count_sources(sources: Iterable[str]) -> str:
    counts = Counter(sources)
    return f"{counts[HISTORY]} from history, {counts[REPLAY]} replayed, {counts[UNKNOWN]} unknown"


async def log_summary(session: AsyncSession, today: date) -> None:
    """One line for the whole graph window, to check the result after a deploy."""
    query = select(PortPresenceDaily.port_id, PortPresenceDaily.data_source).where(
        PortPresenceDaily.stat_date >= today - timedelta(days=COUNT_WINDOW_DAYS)
    )
    rows = (await session.execute(query)).all()
    known = Counter(port_id for port_id, source in rows if source != UNKNOWN)
    without_normal = sorted({port_id for port_id, _ in rows if known[port_id] < MIN_COUNT_DAYS})
    logger.info(
        f"Ships per port, summary of port-days: {_count_sources(source for _, source in rows)}. "
        f"{len(without_normal)} of {len({port_id for port_id, _ in rows})} ports have no normal yet: {without_normal}"
    )


async def missing_days(session: AsyncSession, today: date, now: Optional[datetime] = None) -> list[date]:
    """Finished days of the graph that are not stored yet with the present rule for barges and the present calculation, newest first.

    With ``now`` also the days that can still have changed since they were stored.

    The history must cover the whole day.
    """
    history_start = (await session.execute(select(func.min(VesselStateHistory.started_at)))).scalar()
    if history_start is None:
        return []
    history_day = history_start.astimezone(timezone.utc).date() + timedelta(days=1)
    first = max(today - timedelta(days=COUNT_WINDOW_DAYS), history_day, FIRST_DAY)
    query = select(PortPresenceDaily.stat_date).where(
        PortPresenceDaily.stat_date >= first,
        PortPresenceDaily.shown_ships_rule == SHOWN_SHIPS_RULE,
        PortPresenceDaily.calculation == CALCULATION,
    ).distinct()
    stored = set((await session.execute(query)).scalars().all())
    if now is not None:
        newest = select(PortPresenceDaily.stat_date, func.max(PortPresenceDaily.updated_at)).where(
            PortPresenceDaily.stat_date >= today - timedelta(days=4)
        ).group_by(PortPresenceDaily.stat_date)
        for day, updated_at in (await session.execute(newest)).all():
            final_at = _midnight(day + timedelta(days=1)) + DAY_IS_FINAL_AFTER
            if updated_at < final_at and (now >= final_at or now - updated_at >= REDO_EVERY):
                stored.discard(day)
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
            if not await stays_are_ready(session):
                logger.info("Ships per port: waits for the port stays")
                return 0
            # During a deploy the old worker can still store such days
            await session.execute(delete(PortPresenceDaily).where(PortPresenceDaily.stat_date < FIRST_DAY))
            await session.commit()
            now = datetime.now(timezone.utc)
            days = await missing_days(session, now.date(), now)
        for done, day in enumerate(days):
            if reason := busy_reason():
                logger.info(f"Ships per port: {len(days) - done} days wait, {reason}")
                return done
            async with async_session() as session:
                await record_port_day(session, day)
            await asyncio.sleep(PAUSE_BETWEEN_DAYS_SECONDS)
        if days:
            async with async_session() as session:
                await log_summary(session, datetime.now(timezone.utc).date())
        return len(days)
