"""How the tankers move: how many sail, and how fast, per finished UTC day (docs/fleet-movement.md).

The average speed of all ships follows what we can hear: a new source that brings ships at anchor pulls it down.
Here only ships that sail have a speed, each ship counts once with its own average of the day, and the change
from the day before is also worked out for the ships that were heard on both days.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import extract, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import AISGap, DataCoverageDaily, FleetMovementDaily, Vessel, VesselPosition, VesselStateHistory
from app.services.data_checks.runner import busy_reason
from app.services.port_wait_tracker import port_wait_index_hours
from app.services.ship_records import of_shown_ship
from app.services.vessel_state_classifier import determine_cargo_status
from app.types.fleet_movement import FleetMovement, ShipDay
from app.utils.geo import KNOWN_SPEED_SQL
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE, SHOWN_SHIPS_RULE

logger = logging.getLogger(__name__)

# Raise it when a change of this file gives other values: all days are then worked out again
CALCULATION = 1
MOVING_KNOTS = 3.0  # The live figures (fleet_counts.py) use the state of the ship instead
# Speeds of sailing tankers differ by 3 knots (standard deviation), so with 100 ships the average is sure to 0.6
MIN_SHIPS = 100
# The market does not change the number of ships we hear by a fifth in one day. Our sources do
COVERAGE_STEP = 0.2
RUN_INTERVAL_SECONDS = 30 * 60
STARTUP_DELAY_SECONDS = 5 * 60
PAUSE_BETWEEN_DAYS_SECONDS = 5
STATEMENT_TIMEOUT = "60s"
_LATE_POSITIONS = timedelta(hours=1)

ShipDays = Mapping[int, ShipDay]

# Hours first, as a ship that sails sends more often. A replaced record stands for the ship that it became
_SHIPS_OF_DAY = text(f"""
    WITH ship_hours AS (
        SELECT COALESCE(v.superseded_by_mmsi, p.mmsi) AS mmsi, date_trunc('hour', p.time) AS hour,
               AVG({KNOWN_SPEED_SQL}) AS knots,
               (array_agg(p.draft ORDER BY p.time DESC) FILTER (WHERE p.draft > 0))[1] AS draft
        FROM vessel_positions p JOIN vessels v ON v.mmsi = p.mmsi
        WHERE p.time >= :start AND p.time < :end AND {COMMERCIAL_TANKER_SQL_PREDICATE}
        GROUP BY 1, 2
    ), ships AS (
        SELECT mmsi, COUNT(knots) AS hours_known, COUNT(*) FILTER (WHERE knots > :moving) AS hours_moving,
               AVG(knots) FILTER (WHERE knots > :moving) AS moving_speed,
               (array_agg(draft ORDER BY hour DESC) FILTER (WHERE draft > 0))[1] AS draft
        FROM ship_hours GROUP BY mmsi
    )
    SELECT ships.*, v.length, v.min_draft, v.max_draft FROM ships JOIN vessels v USING (mmsi)
""")
_SHIPS_BY_STATE = text(f"""
    SELECT COUNT(DISTINCT COALESCE(v.superseded_by_mmsi, v.mmsi)) FILTER (WHERE state = 'anchored_waiting') AS waiting,
           COUNT(DISTINCT COALESCE(v.superseded_by_mmsi, v.mmsi)) FILTER (WHERE state = 'floating_storage') AS storage
    FROM vessel_state_history h JOIN vessels v ON v.mmsi = h.mmsi
    WHERE started_at < :end AND (ended_at IS NULL OR ended_at >= :start) AND {COMMERCIAL_TANKER_SQL_PREDICATE}
""")


def _bounds(day: date) -> dict[str, datetime]:
    start = datetime.combine(day, datetime.min.time(), timezone.utc)
    return {"start": start, "end": start + timedelta(days=1)}


async def load_ships_of_day(session: AsyncSession, day: date) -> dict[int, ShipDay]:
    rows = await session.execute(_SHIPS_OF_DAY, {**_bounds(day), "moving": MOVING_KNOTS})
    # The draft of that day, not what the ship carries now. Without a clear answer it stays unknown
    return {
        r.mmsi: ShipDay(
            r.hours_known, r.hours_moving, r.moving_speed,
            determine_cargo_status(r.draft, r.min_draft, r.max_draft, length_m=r.length),
        )
        for r in rows
    }


def _share_moving(ships: Sequence[ShipDay]) -> float:
    return 100.0 * sum(ship.moves for ship in ships) / len(ships)


def _average_speed(ships: Iterable[ShipDay]) -> Optional[float]:
    speeds = [ship.moving_speed for ship in ships if ship.moves]
    return round(mean(speeds), 2) if len(speeds) >= MIN_SHIPS else None


def sum_up(today: ShipDays, day_before: ShipDays) -> FleetMovement:
    """The fleet of one day, and how the ships that were also heard the day before changed."""
    ships = [ship for ship in today.values() if ship.hours_known]
    if len(ships) < MIN_SHIPS:
        return FleetMovement(len(today) or None, *[None] * (len(FleetMovement._fields) - 1))
    moving = [ship for ship in ships if ship.moves]
    loaded = [ship for ship in moving if ship.cargo == "laden"]
    empty = [ship for ship in moving if ship.cargo == "ballast"]

    both = [
        (day_before[mmsi], ship) for mmsi, ship in today.items()
        if ship.hours_known and mmsi in day_before and day_before[mmsi].hours_known
    ]
    both_moving = [(before, now) for before, now in both if before.moves and now.moves]
    share_change = speed_change = None
    if len(both) >= MIN_SHIPS:
        share_change = round(_share_moving([now for _, now in both]) - _share_moving([before for before, _ in both]), 2)
    if len(both_moving) >= MIN_SHIPS:
        speed_change = round(mean(now.moving_speed - before.moving_speed for before, now in both_moving), 3)
    return FleetMovement(
        ships_heard=len(today),
        ships_moving=len(moving),
        moving_share_pct=round(_share_moving(ships), 1),
        moving_speed_kn=_average_speed(moving),
        loaded_ships_moving=len(loaded),
        loaded_speed_kn=_average_speed(loaded),
        empty_ships_moving=len(empty),
        empty_speed_kn=_average_speed(empty),
        same_ships_heard=len(both) or None,
        same_ships_share_change_pts=share_change,
        same_ships_moving=len(both_moving) or None,
        same_ships_speed_change_kn=speed_change,
    )


def coverage_steps(ships_heard: Mapping[date, Optional[int]]) -> set[date]:
    """The days on which we heard at least a fifth more or fewer ships than on the last known day before, or
    that follow a day without data. A chart must not read the change on such a day as news."""
    steps, last_day = set(), None
    for day in sorted(day for day, ships in ships_heard.items() if ships):
        if last_day is not None:
            change = abs(ships_heard[day] / ships_heard[last_day] - 1)
            if change >= COVERAGE_STEP or day - last_day > timedelta(days=1):
                steps.add(day)
        last_day = day
    return steps


async def load_days(session: AsyncSession, since: date) -> list[tuple[FleetMovementDaily, bool]]:
    """The stored days from ``since`` on, newest first, each with whether our coverage changed on it."""
    # Earlier days too, so that a change on the first day is seen
    query = select(FleetMovementDaily).where(FleetMovementDaily.day >= since - timedelta(days=30))
    rows = (await session.execute(query.order_by(FleetMovementDaily.day.desc()))).scalars().all()
    steps = coverage_steps({row.day: row.ships_heard for row in rows})
    return [(row, row.day in steps) for row in rows if row.day >= since]


async def _count_gaps(session: AsyncSession, day: date) -> dict[str, Any]:
    """Unknown before the first gap that we ever stored."""
    start, end = _bounds(day).values()
    first = (await session.execute(select(func.min(AISGap.gap_start)))).scalar()
    if first is None or first >= start:
        return {}
    began = (AISGap.gap_start >= start) & (AISGap.gap_start < end)
    ended = (AISGap.gap_end >= start) & (AISGap.gap_end < end) & (AISGap.status == "resolved")
    hours = extract("epoch", AISGap.gap_end - AISGap.gap_start) / 3600
    new, ended_count, average = (
        await session.execute(
            select(func.count().filter(began), func.count().filter(ended), func.avg(hours).filter(ended)).where(
                began | ended, of_shown_ship(AISGap.mmsi)
            )
        )
    ).one()
    return {
        "new_ais_gaps": new,
        "ended_ais_gaps": ended_count,
        "ended_gap_hours_avg": None if average is None else round(float(average), 2),
    }


async def _count_states(session: AsyncSession, day: date) -> dict[str, Any]:
    """Unknown before the ships had states."""
    bounds = _bounds(day)
    first = (await session.execute(select(func.min(VesselStateHistory.started_at)))).scalar()
    if first is None or first >= bounds["start"]:
        return {}
    ships = (await session.execute(_SHIPS_BY_STATE, bounds)).one()
    return {"waiting_ships": ships.waiting, "floating_storage_ships": ships.storage}


async def _blind_days(session: AsyncSession, days: Sequence[date]) -> set[date]:
    query = select(DataCoverageDaily.stat_date).where(
        DataCoverageDaily.stat_date.in_(days), DataCoverageDaily.status == "blind"
    )
    return set((await session.execute(query)).scalars())


async def record_day(session: AsyncSession, day: date, known: Optional[dict[date, ShipDays]] = None) -> FleetMovement:
    """Work out and store one finished day. ``known`` keeps the ships of a day that the next call needs again."""
    known = {} if known is None else known
    await session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    day_before = day - timedelta(days=1)
    blind = await _blind_days(session, [day, day_before])
    for needed in (day, day_before):
        if needed not in known:
            known[needed] = {} if needed in blind else await load_ships_of_day(session, needed)
    for old in known.keys() - {day, day_before}:
        del known[old]
    movement = sum_up(known[day], known[day_before])
    other: dict[str, Any] = {}
    if day not in blind and known[day]:
        other = {
            **await _count_gaps(session, day),
            **await _count_states(session, day),
            "port_wait_hours": await port_wait_index_hours(session, _bounds(day)["end"], shown_ships_only=True),
        }
    # A day that is worked out again also loses the values that are unknown now
    values = {column.name: None for column in FleetMovementDaily.__table__.columns}
    values |= movement._asdict() | other
    values |= {
        "day": day, "shown_ships_rule": SHOWN_SHIPS_RULE, "calculation": CALCULATION,
        "updated_at": datetime.now(timezone.utc),
    }
    statement = pg_insert(FleetMovementDaily).values(**values)
    await session.execute(statement.on_conflict_do_update(
        index_elements=["day"], set_={name: value for name, value in values.items() if name != "day"},
    ))
    await session.commit()
    return movement


async def missing_days(session: AsyncSession, now: datetime) -> list[date]:
    """Finished days that are not stored with the present rule and calculation, newest first."""
    first = (await session.execute(select(func.min(VesselPosition.time)))).scalar()
    if first is None:
        return []
    query = select(FleetMovementDaily.day).where(
        FleetMovementDaily.shown_ships_rule == SHOWN_SHIPS_RULE, FleetMovementDaily.calculation == CALCULATION
    )
    stored = set((await session.execute(query)).scalars())
    today, first_day = (now - _LATE_POSITIONS).date(), first.astimezone(timezone.utc).date()
    days = (today - timedelta(days=age) for age in range(1, (today - first_day).days + 1))
    return [day for day in days if day not in stored]


class FleetMovementRecorder:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.record_missing_days()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Recording how the fleet moved failed: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def record_missing_days(self) -> int:
        """One day at a time. The rest waits for the next round when the server is busy. So does a day that fails, and
        the older days go on without it. Returns how many days were stored."""
        async with async_session() as session:
            days = await missing_days(session, datetime.now(timezone.utc))
        known: dict[date, ShipDays] = {}
        stored, failed = 0, []
        for done, day in enumerate(days):
            if reason := busy_reason():
                logger.info(f"Fleet movement: {len(days) - done} days wait, {reason}")
                break
            started = time.monotonic()
            try:
                async with async_session() as session:
                    movement = await record_day(session, day, known)
            except Exception as e:
                logger.warning(f"Fleet movement on {day} failed: {type(e).__name__}: {str(e)[:300]}")
                failed.append(day)
            else:
                stored += 1
                logger.info(
                    f"Fleet movement on {day} in {time.monotonic() - started:.1f}s: {movement.ships_moving} of "
                    f"{movement.ships_heard} ships moved, at {movement.moving_speed_kn} kn"
                )
            await asyncio.sleep(PAUSE_BETWEEN_DAYS_SECONDS)
        if failed:
            logger.error(f"Fleet movement: {len(failed)} of {len(days)} days failed, the newest is {failed[0]}. Tried again later")
        return stored
