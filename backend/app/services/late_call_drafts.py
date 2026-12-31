"""Look again at port calls whose cargo change shows only later, as many crews report the new draft days after sailing.

- Every hour: calls of the last days without a cargo change.
- Once: all stored calls, and the barrels of all stored events, which left out the ballast water until then.
  It runs in small steps after a deploy. Old events are kept in `data_repair_undo`; new ones are the calls whose
  outcome was `no_change` or `no_draft` there.
- Once: stored calls that a silence at the berth had split, or whose draft in was read too late. The rows before are
  kept in `data_repair_undo` as `joined_port_calls` and `joined_cargo_events`.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import CargoEvent, DataRepair, DataRepairUndo, PortCall, Vessel
from app.services.cargo_detector import DRAFT_OUT_AFTER, CargoDetector, cargo_moved
from app.services.draft_repair import drafts_are_repaired
from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder
from app.services.ship_records import of_shown_ship
from app.utils.port_calls import (
    LATE_DRAFT, LOADING, NO_CHANGE, NO_DRAFT, UNLOADING, PortCall as CallWindow, classify_call_cargo,
)

logger = logging.getLogger(__name__)

NAME = "late_call_drafts"
SPLIT_NAME = "silent_stay_calls"
_FINISHED = "finished"
_RUN_EVERY_S = 3600
_STARTUP_DELAY_S = 6 * 60
_PAUSE_S = 1.0
_BATCH = 200
_WITHOUT_CARGO = (NO_CHANGE, NO_DRAFT)


async def _limit_time(session: AsyncSession) -> None:
    await session.execute(text("SET LOCAL statement_timeout = '60s'"))


async def _save_old(session: AsyncSession, table: str, key, old_values: dict) -> None:
    row = {"table_name": table, "row_key": str(key), "old_values": old_values}
    await session.execute(insert(DataRepairUndo).values(row).on_conflict_do_nothing())


async def _judge_again(session: AsyncSession, calls: list[PortCall], keep_old: bool) -> int:
    """Give calls without a cargo change the change that was reported later. Returns how many have one now."""
    if not calls:
        return 0
    ships = {
        ship.mmsi: ship
        for ship in (await session.execute(select(Vessel).where(Vessel.mmsi.in_({c.mmsi for c in calls})))).scalars()
    }
    windows = [(c.mmsi, CallWindow(c.port_id, c.arrival_time, c.berth_start, c.departure_time)) for c in calls]
    drafts = await CargoDetector()._call_drafts(session, windows, ships)
    found = 0
    for i, call in enumerate(calls):
        draft_in, draft_out = drafts.get(i, (None, None))
        outcome = classify_call_cargo(draft_in, draft_out, settings.DRAFT_CHANGE_THRESHOLD_M)
        if outcome not in (LOADING, UNLOADING):
            continue
        if keep_old:
            await _save_old(
                session, "port_calls", call.id,
                {"draft_in": call.draft_in, "draft_out": call.draft_out, "outcome": call.outcome, "cargo_event_id": None},
            )
        event = CargoDetector._cargo_event(ships[call.mmsi], windows[i][1], draft_in, draft_out, outcome)
        session.add(event)
        await session.flush([event])
        call.draft_in, call.draft_out, call.outcome, call.cargo_event_id = draft_in, draft_out, outcome, event.id
        found += 1
    return found


async def _next_ids(session: AsyncSession, column, after, *where) -> list:
    query = select(column).where(*where).order_by(column).limit(_BATCH)
    return list((await session.execute(query if after is None else query.where(column > after))).scalars())


async def look_again(since: Optional[datetime] = None) -> int:
    """All calls without a cargo change that ended after ``since``, or all there are."""
    now = datetime.now(timezone.utc)
    where = [PortCall.outcome.in_(_WITHOUT_CARGO), PortCall.departure_time < now - DRAFT_OUT_AFTER]
    if since is not None:
        where.append(PortCall.departure_time >= since)
    found, last = 0, None
    while True:
        async with async_session() as session:
            await _limit_time(session)
            ids = await _next_ids(session, PortCall.id, last, *where)
            if not ids:
                return found
            calls = (await session.execute(select(PortCall).where(PortCall.id.in_(ids)))).scalars().all()
            found += await _judge_again(session, list(calls), keep_old=since is None)
            await session.commit()
        last = ids[-1]
        await asyncio.sleep(_PAUSE_S)


async def _weigh_events_again() -> int:
    """The barrels of every stored event, from the drafts it was made of."""
    changed, last = 0, None
    where = (CargoEvent.draft_arrival.isnot(None), CargoEvent.draft_departure.isnot(None))
    while True:
        async with async_session() as session:
            await _limit_time(session)
            ids = await _next_ids(session, CargoEvent.id, last, *where)
            if not ids:
                return changed
            rows = await session.execute(
                select(CargoEvent, Vessel).join(Vessel, Vessel.mmsi == CargoEvent.mmsi).where(CargoEvent.id.in_(ids))
            )
            for event, ship in rows.all():
                barrels = cargo_moved(ship, event.draft_arrival, event.draft_departure)
                if barrels is None or barrels == event.estimated_volume_barrels:
                    continue
                await _save_old(session, "cargo_events", event.id, {"estimated_volume_barrels": event.estimated_volume_barrels})
                event.estimated_volume_barrels = barrels
                changed += 1
            await session.commit()
        last = ids[-1]
        await asyncio.sleep(_PAUSE_S)


async def correct_split_calls() -> None:
    """Once, over all stored calls: join the halves of a stay that a silence had split, and read short calls again."""
    async with async_session() as session:
        if await session.get(DataRepair, (SPLIT_NAME, _FINISHED)):
            return
        shown = select(func.min(PortCall.departure_time)).where(of_shown_ship(PortCall.mmsi))
        first = (await session.execute(shown)).scalar()
    stats = await CargoDetector().detect(first, judge_short_again=True) if first else {}
    changed = stats.get("replaced", 0) + stats.get("calls", 0)
    async with async_session() as session:
        session.add(DataRepair(name=SPLIT_NAME, part=_FINISHED, rows_changed=changed))
        await session.commit()
    logger.info(f"Split port calls: {changed} calls changed")
    if changed:
        await GlobalOilFeatureBuilder().recompute_cargo_history()


async def correct_history() -> bool:
    """Once. False: wait, as the drafts themselves are not repaired yet."""
    async with async_session() as session:
        if await session.get(DataRepair, (NAME, _FINISHED)):
            return True
        if not await drafts_are_repaired(session):
            return False
    weighed, found = await _weigh_events_again(), await look_again()
    async with async_session() as session:
        session.add(DataRepair(name=NAME, part=_FINISHED, rows_changed=weighed + found))
        await session.commit()
    logger.info(f"Port call history: {weighed} cargoes weighed again, {found} found that were reported late")
    await GlobalOilFeatureBuilder().recompute_cargo_history()
    return True


class LateCallDrafts:
    async def run_periodic(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        while True:
            try:
                if await correct_history():
                    await correct_split_calls()
                    found = await look_again(datetime.now(timezone.utc) - LATE_DRAFT - timedelta(days=1))
                    logger.info(f"Late drafts: {found} more port calls with cargo")
                    if found:
                        await GlobalOilFeatureBuilder().recompute_cargo_history()
            except Exception as e:
                logger.error(f"Late drafts failed, tried again in an hour: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_RUN_EVERY_S)
