"""Repair, once, the drafts that were stored divided by 10 until 2026-12-03 (app.utils.cargo.without_scale_error).

Old positions are compressed, and the server is small. So this runs in the background after a deploy, one chunk
at a time: unpack, repair, pack again. Every finished chunk is written to `data_repairs`; after a restart it
continues with the next. Repeating a chunk changes nothing, because a repaired draft no longer matches.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Optional

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.database import async_session
from app.models import DataRepair
from app.services.data_checks.runner import busy_reason
from app.utils.cargo import DRAFT_SCALE_FIXED, DRAFT_SCALE_LEFTOVERS_END, draft_bounds_sql

logger = logging.getLogger(__name__)

NAME = "drafts_divided_by_10"
_TRANSITS = "chokepoint_transits"
_STARTUP_DELAY_S = 15 * 60  # Until the old containers have stopped and the other jobs have started
_STEP = timedelta(hours=6)
_PAUSE_S = 2.0
_BUSY_WAIT_S = 5 * 60
_RETRY_S = 60 * 60
_MAX_ROUNDS = 24
_MIN_FREE_DISK_GB = 5.0


class Chunk(NamedTuple):
    name: Optional[str]  # None without TimescaleDB
    start: datetime
    end: datetime
    compressed: bool


def _repair_sql(table: str, column: str, time_column: str, start: datetime, end: datetime, before_fix: bool) -> str:
    low, high = draft_bounds_sql("v.length")
    metres = f"round((p.{column} * 10)::numeric, 1)"
    known = f"v.length > 0 AND {metres} > 1 AND {metres} BETWEEN ({low}) AND ({high})"
    if before_fix:
        unknown = f"COALESCE(v.length, 0) <= 0 AND {metres} > 2.53 AND {metres} <= 25.3"
        no_draft = f"p.{column} BETWEEN 2.5495 AND 2.5505"
        wrong, value = f"({known}) OR ({unknown}) OR {no_draft}", f"CASE WHEN {no_draft} THEN NULL ELSE {metres} END"
    else:  # A ship that had not reported again yet
        wrong, value = f"{known} AND p.{column} < ({low})", metres
    # The times are written into the query, so that it is planned with only the chunks it needs
    return (
        f"UPDATE {table} p SET {column} = {value} FROM vessels v WHERE v.mmsi = p.mmsi "
        f"AND p.{time_column} >= '{start.isoformat()}' AND p.{time_column} < '{end.isoformat()}' "
        f"AND p.{column} <= 2.5505 AND ({wrong})"
    )


async def _run(sql: str, timeout: str = "60s") -> int:
    async with async_session() as session:
        await session.execute(text(f"SET LOCAL statement_timeout = '{timeout}'"))
        await session.execute(text("SET LOCAL lock_timeout = '10s'"))  # Do not hold up readers behind us
        changed = (await session.execute(text(sql.replace(":", r"\:")))).rowcount
        await session.commit()
    return changed


async def _repair_period(table: str, column: str, time_column: str, start: datetime, end: datetime) -> int:
    changed = 0
    end = min(end, DRAFT_SCALE_LEFTOVERS_END)
    while start < end:
        before_fix = start < DRAFT_SCALE_FIXED
        stop = min(start + _STEP, end, DRAFT_SCALE_FIXED if before_fix else end)
        changed += await _run(_repair_sql(table, column, time_column, start, stop, before_fix))
        start = stop
    return changed


async def _load_chunks() -> list[Chunk]:
    async with async_session() as session:
        if await session.scalar(text("SELECT to_regclass('timescaledb_information.chunks')")):
            rows = await session.execute(
                text(
                    "SELECT format('%I.%I', chunk_schema, chunk_name), range_start, range_end, is_compressed "
                    "FROM timescaledb_information.chunks WHERE hypertable_name = 'vessel_positions' "
                    "AND range_start < :end ORDER BY range_start DESC"  # Newest first: those are looked at most
                ),
                {"end": DRAFT_SCALE_LEFTOVERS_END},
            )
            return [Chunk(name, start, end, bool(compressed)) for name, start, end, compressed in rows]
        first = await session.scalar(text("SELECT min(time) FROM vessel_positions"))
    return [Chunk(None, first, DRAFT_SCALE_LEFTOVERS_END, False)] if first and first < DRAFT_SCALE_LEFTOVERS_END else []


async def _repair_chunk(chunk: Chunk) -> int:
    if not chunk.compressed:
        return await _repair_period("vessel_positions", "draft", "time", chunk.start, chunk.end)
    await _run(f"SELECT decompress_chunk('{chunk.name}', if_compressed => true)", "10min")
    try:
        return await _repair_period("vessel_positions", "draft", "time", chunk.start, chunk.end)
    finally:  # If this fails too, the compression policy packs it later
        await _run(f"SELECT compress_chunk('{chunk.name}', if_not_compressed => true)", "10min")


async def _mark_done(part: str, changed: int) -> None:
    row = {"name": NAME, "part": part, "rows_changed": changed, "done_at": datetime.now(timezone.utc)}
    async with async_session() as session:
        await session.execute(insert(DataRepair).values(row).on_conflict_do_nothing())
        await session.commit()


async def _wait_for_a_quiet_server() -> None:
    while True:
        free_gb = shutil.disk_usage("/").free / 1024**3
        reason = f"only {free_gb:.1f} GB of disk is free" if free_gb < _MIN_FREE_DISK_GB else busy_reason()
        if reason is None:
            return
        logger.info(f"Draft repair waits: {reason}")
        await asyncio.sleep(_BUSY_WAIT_S)


async def repair_drafts() -> tuple[int, int]:
    """Repair what is not finished yet. Returns how many rows changed and how many parts failed."""
    async with async_session() as session:
        done = set((await session.execute(select(DataRepair.part).where(DataRepair.name == NAME))).scalars())
    total = failed = 0
    parts: list[tuple[str, Optional[Chunk]]] = [(_TRANSITS, None)]
    parts += [(chunk.start.astimezone(timezone.utc).isoformat(), chunk) for chunk in await _load_chunks()]
    for part, chunk in parts:
        if part in done:
            continue
        await _wait_for_a_quiet_server()
        try:
            if chunk is None:
                async with async_session() as session:
                    first = await session.scalar(text("SELECT min(entry_time) FROM chokepoint_transits"))
                start = first or DRAFT_SCALE_LEFTOVERS_END
                changed = await _repair_period(_TRANSITS, "draft_on_entry", "entry_time", start, DRAFT_SCALE_LEFTOVERS_END)
            else:
                changed = await _repair_chunk(chunk)
            await _mark_done(part, changed)
            total += changed
            logger.info(f"Draft repair: {part} finished, {changed} drafts repaired")
        except Exception as e:
            failed += 1
            logger.warning(f"Draft repair: {part} failed, will be tried again: {type(e).__name__}: {str(e)[:300]}")
        await asyncio.sleep(_PAUSE_S)
    return total, failed


class DraftRepair:
    async def run_once(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        for _ in range(_MAX_ROUNDS):
            try:
                total, failed = await repair_drafts()
                if not failed:
                    logger.info(f"Draft repair is complete, {total} drafts repaired since the start")
                    return
            except Exception as e:
                logger.warning(f"Draft repair stopped, will be tried again: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_RETRY_S)
        logger.error("Draft repair is not complete: some days failed every time")
