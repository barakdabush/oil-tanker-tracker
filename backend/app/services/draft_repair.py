"""Repair, once, the drafts stored divided by 10 until 2026-12-03, and what was worked out from them.

- Positions from before the fix: every draft was divided, so it is multiplied by 10.
- Positions after it: a ship kept its old draft until it reported again. A draft that is impossible for the
  ship's size is multiplied by 10 when the ship had that draft before the fix.
- A draft that is still impossible becomes unknown, as ingestion does with new ones.
- Then strait passages, port calls and cargo events are worked out again from the repaired positions.

Runs in the background after a deploy, one chunk at a time, as the server is small and old positions are
compressed. A repaired draft can look like a divided one, so each part is marked in `data_repairs` in the same
transaction and never repeated. Old values are kept in `data_repair_undo`, except of positions from before the
fix that were multiplied: divide those by 10 again.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Iterable, Optional

from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import CargoEvent, DataRepair, DataRepairUndo, PortCall, Vessel
from app.services.cargo_detector import CargoDetector
from app.services.chokepoint_monitor import _resolve_transit_cargo
from app.services.data_checks.runner import busy_reason
from app.types.data_repair import DraftFix, PositionChunk
from app.utils.cargo import draft_is_valid_sql, is_draft_physically_valid
from app.utils.port_calls import LOADING, NO_DRAFT, UNLOADING, PortCall as CallWindow, classify_call_cargo

logger = logging.getLogger(__name__)

NAME = "drafts_divided_by_10"
DRAFT_SCALE_FIXED = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)  # 4f585ee
_FINISHED = "finished"
_MAX_DIVIDED_DRAFT_M = 2.55  # 25.5 m, the highest AIS value. Above it a draft was never divided
_CALL_DRAFT_WINDOW = timedelta(days=3)  # A call uses drafts from up to 72 h before arrival
_STARTUP_DELAY_S = 2 * 60  # Until the old containers have stopped writing
_PAUSE_S = 2.0
_BUSY_WAIT_S = 60
_RETRY_S = 30 * 60
_MAX_ROUNDS = 48
_MIN_FREE_DISK_GB = 5.0
_BATCH = 200


def correct_draft(stored: float, when: datetime, length_m: Optional[float], before_fix: set[float]) -> Optional[float]:
    """The draft to store. ``before_fix``: the ship's repaired drafts from before the fix."""
    metres = round(stored * 10, 1)
    divided = stored <= _MAX_DIVIDED_DRAFT_M and (when < DRAFT_SCALE_FIXED or metres in before_fix)
    if when >= DRAFT_SCALE_FIXED and length_m and is_draft_physically_valid(stored, length_m):
        return stored
    value = metres if divided else stored
    return value if is_draft_physically_valid(value, length_m) else None


def _valid_or_none(draft: Optional[float], length_m: Optional[float]) -> Optional[float]:
    return draft if is_draft_physically_valid(draft, length_m) else None


async def drafts_are_repaired(session: AsyncSession) -> bool:
    """Jobs that store results worked out from old drafts wait for this."""
    return await session.get(DataRepair, (NAME, _FINISHED)) is not None


async def _finished_parts() -> set[str]:
    async with async_session() as session:
        return set((await session.execute(select(DataRepair.part).where(DataRepair.name == NAME))).scalars())


async def _set_limits(session: AsyncSession, minutes: int = 10) -> None:
    await session.execute(text(f"SET LOCAL statement_timeout = '{minutes}min'"))
    await session.execute(text("SET LOCAL lock_timeout = '10s'"))  # Do not hold up readers behind us


def _mark_done(session: AsyncSession, part: str, changed: int) -> None:
    session.add(DataRepair(name=NAME, part=part, rows_changed=changed))


async def _save_old(session: AsyncSession, table: str, key: Any, old_values: dict) -> None:
    row = {"table_name": table, "row_key": str(key), "old_values": old_values}
    await session.execute(insert(DataRepairUndo).values(row).on_conflict_do_nothing())


async def _wait_for_a_quiet_server() -> None:
    while True:
        free_gb = shutil.disk_usage("/").free / 1024**3
        reason = f"only {free_gb:.1f} GB of disk is free" if free_gb < _MIN_FREE_DISK_GB else busy_reason()
        if reason is None:
            return
        logger.info(f"Draft repair waits: {reason}")
        await asyncio.sleep(_BUSY_WAIT_S)


# ── Positions ──


async def load_chunks() -> list[PositionChunk]:
    """Newest first: those are looked at most."""
    async with async_session() as session:
        if await session.scalar(text("SELECT to_regclass('timescaledb_information.chunks')")):
            rows = await session.execute(
                text(
                    "SELECT format('%I.%I', chunk_schema, chunk_name), range_start, range_end, is_compressed "
                    "FROM timescaledb_information.chunks WHERE hypertable_name = 'vessel_positions' "
                    "ORDER BY range_start DESC"
                )
            )
            return [PositionChunk(name, start, end, bool(packed)) for name, start, end, packed in rows]
        first, last = (await session.execute(text("SELECT min(time), max(time) FROM vessel_positions"))).one()
    return [PositionChunk(None, first, last + timedelta(seconds=1), False)] if first else []


async def _use_chunk(chunk: PositionChunk, function: str, option: str) -> None:
    async with async_session() as session:
        await _set_limits(session)
        await session.execute(text(f"SELECT {function}('{chunk.name}', {option} => true)"))
        await session.commit()


def _period(start: datetime, end: datetime) -> str:
    # Written into the query, so that it is planned with only the chunks it needs
    return f"p.time >= '{start.isoformat()}' AND p.time < '{end.isoformat()}'".replace(":", r"\:")


async def _multiply_all(session: AsyncSession, start: datetime, end: datetime) -> int:
    """Before the fix every draft was divided."""
    metres = r"round((p.draft * 10)\:\:numeric, 1)\:\:float8"
    rows = f"p.mmsi = v.mmsi AND {_period(start, end)} AND p.draft <= {_MAX_DIVIDED_DRAFT_M}"
    valid = draft_is_valid_sql(metres, "v.length")
    await session.execute(
        text(
            "INSERT INTO data_repair_undo SELECT 'vessel_positions', concat_ws('|', p.mmsi, p.time), "
            f"jsonb_build_object('draft', p.draft) FROM vessel_positions p, vessels v WHERE {rows} AND NOT {valid} "
            "ON CONFLICT DO NOTHING"
        )
    )
    update = f"UPDATE vessel_positions p SET draft = CASE WHEN {valid} THEN {metres} END FROM vessels v WHERE {rows}"
    return (await session.execute(text(update))).rowcount


async def _apply_fixes(session: AsyncSession, start: datetime, end: datetime, fixes: Iterable[DraftFix]) -> int:
    params = {"ships": [f.mmsi for f in fixes], "stored": [f.stored for f in fixes], "correct": [f.correct for f in fixes]}
    source = (
        "unnest(CAST(:ships AS bigint[]), CAST(:stored AS float8[]), CAST(:correct AS float8[])) "
        f"AS f(mmsi, stored, correct) WHERE p.mmsi = f.mmsi AND p.draft = f.stored AND {_period(start, end)}"
    )
    await session.execute(
        text(
            "INSERT INTO data_repair_undo SELECT 'vessel_positions', concat_ws('|', p.mmsi, p.time), "
            f"jsonb_build_object('draft', p.draft) FROM vessel_positions p, {source} ON CONFLICT DO NOTHING"
        ),
        params,
    )
    return (await session.execute(text(f"UPDATE vessel_positions p SET draft = f.correct FROM {source}"), params)).rowcount


async def find_wrong_drafts_after_fix() -> dict[datetime, list[DraftFix]]:
    """``{day: what to correct}``. Needs the positions from before the fix to be repaired already."""
    async with async_session() as session:
        await _set_limits(session)
        rows = (
            await session.execute(
                text(
                    r"SELECT date_trunc('day', p.time, 'UTC') AS day, p.mmsi, p.draft, max(v.length) AS length "
                    f"FROM vessel_positions p JOIN vessels v ON v.mmsi = p.mmsi "
                    f"WHERE {_period(DRAFT_SCALE_FIXED, datetime.now(timezone.utc))} AND (NOT "
                    f"{draft_is_valid_sql('p.draft', 'v.length')} OR (COALESCE(v.length, 0) <= 0 AND "
                    f"p.draft <= {_MAX_DIVIDED_DRAFT_M})) GROUP BY 1, 2, 3"
                )
            )
        ).all()
        known: dict[int, set[float]] = defaultdict(set)
        ships = sorted({r.mmsi for r in rows})
        for i in range(0, len(ships), _BATCH):
            drafts = await session.execute(
                text(
                    "SELECT DISTINCT mmsi, draft FROM vessel_positions WHERE mmsi = ANY(CAST(:ships AS bigint[])) "
                    "AND time < :fixed AND draft IS NOT NULL"
                ),
                {"ships": ships[i : i + _BATCH], "fixed": DRAFT_SCALE_FIXED},
            )
            for mmsi, draft in drafts:
                known[mmsi].add(draft)
    fixes: dict[datetime, list[DraftFix]] = defaultdict(list)
    for r in rows:
        correct = correct_draft(r.draft, max(r.day, DRAFT_SCALE_FIXED), r.length, known[r.mmsi])
        if correct != r.draft:
            fixes[r.day].append(DraftFix(r.mmsi, r.draft, correct))
    return fixes


async def _repair_chunk(chunk: PositionChunk, part: str, fixes: Optional[list[DraftFix]] = None) -> int:
    """Without ``fixes``: the time before the fix. With them: the time after it."""
    if chunk.compressed:
        await _use_chunk(chunk, "decompress_chunk", "if_compressed")
    try:
        async with async_session() as session:
            await _set_limits(session)
            if fixes is None:
                changed = await _multiply_all(session, chunk.start, min(chunk.end, DRAFT_SCALE_FIXED))
            else:
                changed = await _apply_fixes(session, max(chunk.start, DRAFT_SCALE_FIXED), chunk.end, fixes)
            _mark_done(session, part, changed)
            await session.commit()
        return changed
    finally:  # If this fails too, the compression policy packs it later
        if chunk.compressed:
            await _use_chunk(chunk, "compress_chunk", "if_not_compressed")


# ── What was worked out from the positions ──


async def _repair_transits(session: AsyncSession) -> int:
    """Passages with a wrong draft get the one the ship had when it entered, and its cargo again."""
    rows = (
        await session.execute(
            text(
                "SELECT t.id, t.time, t.entry_time, t.draft_on_entry, t.cargo_status, t.estimated_barrels, v.length, v.beam, v.dwt, "
                "v.min_draft, v.max_draft, (SELECT p.draft FROM vessel_positions p WHERE p.mmsi = t.mmsi "
                "AND p.draft IS NOT NULL AND p.time BETWEEN t.entry_time - INTERVAL '24 hours' "
                "AND t.entry_time + INTERVAL '30 minutes' ORDER BY p.time DESC LIMIT 1) AS draft "
                "FROM chokepoint_transits t JOIN vessels v ON v.mmsi = t.mmsi "
                "WHERE (t.draft_on_entry <= :divided AND (t.entry_time < :fixed OR COALESCE(v.length, 0) <= 0)) "
                f"OR NOT {draft_is_valid_sql('t.draft_on_entry', 'v.length')}"
            ),
            {"fixed": DRAFT_SCALE_FIXED, "divided": _MAX_DIVIDED_DRAFT_M},
        )
    ).all()
    for r in rows:
        draft = _valid_or_none(r.draft, r.length)
        if draft is None and r.draft_on_entry:
            draft = correct_draft(r.draft_on_entry, r.entry_time, r.length, set())
        # Without a draft the cargo is unknown: the ship's status of today says nothing about that day
        ship = SimpleNamespace(length=r.length, beam=r.beam, dwt=r.dwt, min_draft=r.min_draft, max_draft=r.max_draft)
        status, barrels = _resolve_transit_cargo(draft_on_entry=draft, vessel=ship)
        old = {"draft_on_entry": r.draft_on_entry, "cargo_status": r.cargo_status, "estimated_barrels": r.estimated_barrels}
        await _save_old(session, "chokepoint_transits", r.id, old)
        await session.execute(
            text(
                "UPDATE chokepoint_transits SET draft_on_entry = :draft, cargo_status = :status, "
                "estimated_barrels = :barrels WHERE id = :id AND time = :time"
            ),
            {"draft": draft, "status": status, "barrels": barrels, "id": r.id, "time": r.time},
        )
    return len(rows)


_EVENT_FIELDS = (
    "event_type", "draft_arrival", "draft_departure", "draft_change", "estimated_volume_barrels", "confidence",
)


def _old_event(event: CargoEvent) -> dict:
    """The whole row, as events without a real draft change are deleted."""
    values = {column.name: getattr(event, column.name) for column in CargoEvent.__table__.columns}
    return {k: v if v is None or isinstance(v, (int, float)) else str(v) for k, v in values.items()}


async def _repair_calls(session: AsyncSession, calls: list[tuple[Optional[PortCall], Optional[CargoEvent]]]) -> int:
    """Judge port calls again. An event without a call is from the detector before `port_calls` existed."""
    windows = []
    for call, event in calls:
        source = call or event
        arrival, port_id = source.arrival_time or source.departure_time, source.port_id
        windows.append((source.mmsi, CallWindow(port_id, arrival, arrival, source.departure_time)))
    ships = {mmsi: await session.get(Vessel, mmsi) for mmsi, _ in windows}
    drafts = await CargoDetector()._call_drafts(session, windows, ships)
    changed = 0
    for i, (call, event) in enumerate(calls):
        mmsi, window = windows[i]
        ship = ships[mmsi]
        draft_in, draft_out = drafts.get(i, (None, None))
        if event is not None:  # The positions may be gone. Then the event's own drafts are what is left
            if draft_in is None and event.draft_arrival:
                draft_in = correct_draft(event.draft_arrival, window.arrival_time, ship.length, set())
            if draft_out is None and event.draft_departure:
                draft_out = correct_draft(event.draft_departure, window.departure_time, ship.length, set())
        outcome = classify_call_cargo(draft_in, draft_out, settings.DRAFT_CHANGE_THRESHOLD_M)
        if event is not None and outcome == NO_DRAFT:
            own = ((event.draft_arrival, draft_in), (event.draft_departure, draft_out))
            if not any(stored and repaired is None for stored, repaired in own):
                continue  # Nothing shows that this event is wrong, only that its drafts were never known
        same_event = (event.draft_arrival, event.draft_departure) == (draft_in, draft_out) if event else outcome not in (
            LOADING, UNLOADING
        )
        if same_event and (call is None or (call.draft_in, call.draft_out, call.outcome) == (draft_in, draft_out, outcome)):
            continue
        changed += 1
        if event is not None:
            await _save_old(session, "cargo_events", event.id, _old_event(event))
        if call is not None:
            old = {"draft_in": call.draft_in, "draft_out": call.draft_out, "outcome": call.outcome,
                   "cargo_event_id": str(call.cargo_event_id) if call.cargo_event_id else None}
            await _save_old(session, "port_calls", call.id, old)
            call.draft_in, call.draft_out, call.outcome = draft_in, draft_out, outcome
        if outcome in (LOADING, UNLOADING):
            right = CargoDetector._cargo_event(ship, window, draft_in, draft_out, outcome)
            if event is not None:
                for field in _EVENT_FIELDS:
                    setattr(event, field, getattr(right, field))
            else:
                session.add(right)
                await session.flush([right])
                call.cargo_event_id = right.id
        elif event is not None:
            if call is not None:
                call.cargo_event_id = None
                await session.flush([call])
            await session.delete(event)
    return changed


async def _repair_port_calls(session: AsyncSession) -> int:
    """Calls that may have used a divided draft, and later ones where a wrong draft was left out.

    A later call can have used one too, if the length of the ship is unknown.
    """
    until = DRAFT_SCALE_FIXED + _CALL_DRAFT_WINDOW
    calls = (
        await session.execute(
            select(PortCall, CargoEvent)
            .outerjoin(CargoEvent, CargoEvent.id == PortCall.cargo_event_id)
            .where(
                or_(
                    PortCall.arrival_time < until,
                    PortCall.outcome == NO_DRAFT,
                    PortCall.draft_in <= _MAX_DIVIDED_DRAFT_M,
                    PortCall.draft_out <= _MAX_DIVIDED_DRAFT_M,
                )
            )
        )
    ).all()
    linked = select(PortCall.cargo_event_id).where(PortCall.cargo_event_id.isnot(None))
    alone = (
        await session.execute(
            select(CargoEvent).where(
                and_(
                    CargoEvent.id.not_in(linked),
                    CargoEvent.departure_time.isnot(None),
                    or_(CargoEvent.arrival_time < until, CargoEvent.departure_time < until),
                )
            )
        )
    ).scalars().all()
    work = [tuple(row) for row in calls] + [(None, event) for event in alone]
    changed = 0
    for i in range(0, len(work), _BATCH):
        changed += await _repair_calls(session, work[i : i + _BATCH])
        await session.flush()
    return changed


# ── The whole repair ──


class _Round:
    """One attempt at everything that is not finished yet."""

    def __init__(self, done: set[str]):
        self.done, self.changed, self.failed = done, 0, 0

    async def run(self, part: str, work) -> None:
        if part in self.done:
            return
        await _wait_for_a_quiet_server()
        try:
            changed = await work()
            self.changed += changed
            logger.info(f"Draft repair: {part} finished, {changed} rows changed")
        except Exception as e:
            self.failed += 1
            logger.warning(f"Draft repair: {part} failed, will be tried again: {type(e).__name__}: {str(e)[:300]}")
        await asyncio.sleep(_PAUSE_S)


def _in_one_transaction(part: str, repair):
    async def work() -> int:
        async with async_session() as session:
            await _set_limits(session)
            changed = await repair(session)
            _mark_done(session, part, changed)
            await session.commit()
        return changed

    return work


async def repair_drafts() -> tuple[int, int]:
    """Repair what is not finished yet, each step from the results of the one before.

    Returns how many rows changed and how many parts failed.
    """
    this = _Round(await _finished_parts())
    if _FINISHED in this.done:
        return 0, 0
    for chunk in await load_chunks():
        if chunk.start < DRAFT_SCALE_FIXED:
            part = f"before the fix, {chunk.start.astimezone(timezone.utc):%Y-%m-%d %H:%M}"
            await this.run(part, lambda chunk=chunk, part=part: _repair_chunk(chunk, part))
    if this.failed:
        return this.changed, this.failed

    fixes = await find_wrong_drafts_after_fix()
    for chunk in await load_chunks():
        wrong = {fix for day, found in fixes.items() if day < chunk.end and day + timedelta(days=1) > chunk.start for fix in found}
        if wrong and chunk.end > DRAFT_SCALE_FIXED:
            part = f"after the fix, {chunk.start.astimezone(timezone.utc):%Y-%m-%d %H:%M}"
            await this.run(part, lambda chunk=chunk, part=part, wrong=list(wrong): _repair_chunk(chunk, part, wrong))
    if this.failed:
        return this.changed, this.failed

    for part, repair in (("strait passages", _repair_transits), ("port calls and cargo", _repair_port_calls)):
        await this.run(part, _in_one_transaction(part, repair))
    if not this.failed:
        async with async_session() as session:
            _mark_done(session, _FINISHED, 0)
            await session.commit()
    return this.changed, this.failed


class DraftRepair:
    async def run_once(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        for _ in range(_MAX_ROUNDS):
            try:
                changed, failed = await repair_drafts()
                if not failed:
                    logger.info(f"Draft repair is complete, {changed} rows changed since the start")
                    return
            except Exception as e:
                logger.warning(f"Draft repair stopped, will be tried again: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_RETRY_S)
        logger.error("Draft repair is not complete: some parts failed every time")
