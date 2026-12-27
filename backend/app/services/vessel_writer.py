"""Centralized write helpers for the ``vessels`` table.

All concurrent writers to ``vessels`` (AIS ingestion, state classification,
position cleanup) must acquire row locks in ascending ``mmsi`` order to avoid
PostgreSQL circular deadlocks (SQLSTATE 40P01). This module centralizes
deterministic ordering and bounded deadlock retries.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timezone
from typing import TypeVar

from sqlalchemy import and_, case, func, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vessel, VesselPosition
from app.utils.cargo import DWT_SOURCE_SISTERS
from app.utils.tanker_types import SOURCES_ABOVE_FEED

logger = logging.getLogger(__name__)

T = TypeVar("T")

DEADLOCK_SQLSTATE = "40P01"
DEFAULT_DEADLOCK_MAX_ATTEMPTS = 3
DEFAULT_DEADLOCK_BASE_DELAY_S = 0.05
DEFAULT_DEADLOCK_MAX_DELAY_S = 0.25


# PostgreSQL's driver refuses a statement with more bound values than this
MAX_QUERY_ARGUMENTS = 32767


def _statement_sized(rows: list[dict], model) -> Iterable[list[dict]]:
    """Split ``rows`` so that one INSERT of ``model`` stays within MAX_QUERY_ARGUMENTS."""
    size = MAX_QUERY_ARGUMENTS // len(model.__table__.columns)
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def is_deadlock_error(exc: BaseException) -> bool:
    """Return True if *exc* (or a wrapped DBAPI/asyncpg cause) is a PG deadlock."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if getattr(current, "sqlstate", None) == DEADLOCK_SQLSTATE:
            return True
        if getattr(current, "pgcode", None) == DEADLOCK_SQLSTATE:
            return True
        if type(current).__name__ == "DeadlockDetectedError":
            return True
        next_exc = getattr(current, "orig", None) or current.__cause__ or current.__context__
        current = next_exc if isinstance(next_exc, BaseException) else None
    return False


async def run_with_deadlock_retry(
    operation: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = DEFAULT_DEADLOCK_MAX_ATTEMPTS,
    base_delay: float = DEFAULT_DEADLOCK_BASE_DELAY_S,
    max_delay: float = DEFAULT_DEADLOCK_MAX_DELAY_S,
    label: str = "db_write",
) -> T:
    """Execute *operation* with bounded jittered retries on PostgreSQL deadlocks.

    Callers should create a fresh DB session inside *operation* because a
    deadlocked PostgreSQL transaction is aborted and cannot be reused.
    """
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            if not is_deadlock_error(exc) or attempt >= attempts:
                raise
            delay = random.uniform(base_delay, max_delay) * attempt
            logger.warning(
                "PostgreSQL deadlock during %s (attempt %d/%d); retrying in %.3fs",
                label,
                attempt,
                attempts,
                delay,
            )
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def _normalize_vessel_rows(
    vessels: Iterable[dict],
    *,
    now: datetime,
) -> tuple[list[dict], set[str]]:
    """Return vessel dicts sorted by ``mmsi ASC`` with uniform keys."""
    sorted_input = sorted(vessels, key=lambda v: v["mmsi"])
    all_keys: set[str] = set()
    for row in sorted_input:
        all_keys.update(row.keys())
    all_keys.add("updated_at")

    normalized: list[dict] = []
    for row in sorted_input:
        item = {key: row.get(key, None) for key in all_keys}
        item["updated_at"] = now
        normalized.append(item)
    return normalized, all_keys


def _sort_position_rows(positions: Iterable[dict]) -> list[dict]:
    """Return position dicts sorted by ``(mmsi, time)`` ascending."""
    return sorted(
        positions,
        key=lambda p: (
            p["mmsi"],
            p["time"].timestamp() if isinstance(p.get("time"), datetime) else 0.0,
        ),
    )


def _vessel_upsert(rows: list[dict], all_keys: set[str]):
    """INSERT of ``rows`` that updates known vessels with newer, non-null values."""
    v_stmt = pg_insert(Vessel).values(rows)

    set_clause = {}
    for col_name in sorted(all_keys):
        if col_name in ("mmsi", "created_at"):
            continue
        if col_name == "updated_at":
            set_clause[col_name] = v_stmt.excluded[col_name]
        else:
            # Only update if the incoming value is not NULL
            stored = getattr(Vessel, col_name)
            newest = func.coalesce(v_stmt.excluded[col_name], stored)
            if col_name in ("dwt", "dwt_source"):
                # The register job writes these from another process, so the feeds may not know yet
                # that a deadweight has a source. A sourced one is never replaced here.
                # A feed's own figure does replace one borrowed from sister ships
                is_kept = and_(
                    Vessel.dwt_source.isnot(None),
                    or_(Vessel.dwt_source != DWT_SOURCE_SISTERS, v_stmt.excluded.dwt_source.is_(None)),
                )
                newest = case((is_kept, stored), else_=newest)
            elif col_name == "last_speed" and "last_lat" in all_keys:
                # A new position without a speed: the speed at the old position says nothing about it
                newest = case((v_stmt.excluded.last_lat.isnot(None), v_stmt.excluded.last_speed), else_=stored)
            elif col_name in ("tanker_type", "tanker_type_source"):
                newest = case((Vessel.tanker_type_source.in_(SOURCES_ABOVE_FEED), stored), else_=newest)
            set_clause[col_name] = newest

    return v_stmt.on_conflict_do_update(
        index_elements=["mmsi"],
        set_=set_clause,
        # Only update if the incoming data is newer or existing has no last_seen
        where=(
            (v_stmt.excluded.last_seen == None)  # noqa: E711
            | (Vessel.last_seen == None)  # noqa: E711
            | (v_stmt.excluded.last_seen >= Vessel.last_seen)
        ),
    )


async def upsert_vessels_and_positions(
    session: AsyncSession,
    vessels: Iterable[dict],
    positions: Iterable[dict] = (),
    *,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Bulk-upsert vessels and insert positions in deterministic ``mmsi ASC`` order."""
    ts = now or datetime.now(timezone.utc)
    vessel_list, all_keys = _normalize_vessel_rows(vessels, now=ts)
    position_list = _sort_position_rows(positions)

    for rows in _statement_sized(vessel_list, Vessel):
        await session.execute(_vessel_upsert(rows, all_keys))

    for rows in _statement_sized(position_list, VesselPosition):
        await session.execute(pg_insert(VesselPosition).values(rows).on_conflict_do_nothing())

    return len(vessel_list), len(position_list)


async def update_existing_vessel_dimensions(
    session: AsyncSession,
    dim_updates: Iterable[dict],
    *,
    now: datetime | None = None,
) -> int:
    """Update length/beam on already-persisted vessels in ascending MMSI order.

    Strictly issues ``UPDATE`` statements (never inserts new rows) and never
    touches ``last_seen``, so previously-whitelisted vessels later discovered to
    be short craft are immediately filtered by queries and re-seeded across restarts.
    """
    sorted_updates = sorted(dim_updates, key=lambda item: item["mmsi"])
    if not sorted_updates:
        return 0
    ts = now or datetime.now(timezone.utc)
    count = 0
    for item in sorted_updates:
        values: dict = {"updated_at": ts}
        if item.get("length") is not None:
            values["length"] = item["length"]
        if item.get("beam") is not None:
            values["beam"] = item["beam"]
        if len(values) == 1:
            continue
        await session.execute(
            update(Vessel).where(Vessel.mmsi == item["mmsi"]).values(**values)
        )
        count += 1
    return count


async def retire_vessels(
    session: AsyncSession,
    mmsis: Iterable[int],
    *,
    now: datetime | None = None,
) -> int:
    """Retire duplicate/superseded vessels by clearing active position and IMO in ascending MMSI order.

    Never deletes rows from ``vessels`` because compressed TimescaleDB chunks on
    ``vessel_positions`` hold foreign keys referencing ``vessels.mmsi``.
    """
    sorted_mmsis = sorted(set(mmsis))
    if not sorted_mmsis:
        return 0
    ts = now or datetime.now(timezone.utc)
    count = 0
    for target_mmsi in sorted_mmsis:
        await session.execute(
            update(Vessel)
            .where(Vessel.mmsi == target_mmsi)
            .values(
                imo=None,
                last_lat=None,
                last_lon=None,
                operational_state=None,
                updated_at=ts,
            )
        )
        count += 1
    return count


async def clear_vessel_imos(
    session: AsyncSession,
    mmsis: Iterable[int],
    *,
    now: datetime | None = None,
) -> int:
    """Clear cloned/invalid IMO values on existing vessels in ascending MMSI order.

    Strictly issues ``UPDATE`` statements touching only ``imo`` and ``updated_at``
    so live vessels broadcasting a cloned IMO keep their own track without
    retaining a duplicate IMO in Postgres.
    """
    sorted_mmsis = sorted(set(mmsis))
    if not sorted_mmsis:
        return 0
    ts = now or datetime.now(timezone.utc)
    count = 0
    for target_mmsi in sorted_mmsis:
        await session.execute(
            update(Vessel)
            .where(Vessel.mmsi == target_mmsi)
            .values(
                imo=None,
                updated_at=ts,
            )
        )
        count += 1
    return count


async def flush_vessels_and_positions(
    session_factory: Callable[[], object],
    vessels: Iterable[dict],
    positions: Iterable[dict] = (),
    *,
    dim_updates: Iterable[dict] = (),
    retire_mmsis: Iterable[int] = (),
    clear_imo_mmsis: Iterable[int] = (),
    now: datetime | None = None,
    max_attempts: int = DEFAULT_DEADLOCK_MAX_ATTEMPTS,
) -> tuple[int, int]:
    """Commit a batch of vessel upserts and positions with deadlock retry."""
    vessel_rows = list(vessels)
    position_rows = list(positions)
    dim_update_rows = list(dim_updates)
    retire_mmsi_list = sorted(set(retire_mmsis))
    retire_set = set(retire_mmsi_list)
    clear_imo_mmsi_list = sorted(m for m in set(clear_imo_mmsis) if m not in retire_set)
    ts = now or datetime.now(timezone.utc)

    async def _attempt() -> tuple[int, int]:
        async with session_factory() as session:
            counts = await upsert_vessels_and_positions(
                session,
                vessel_rows,
                position_rows,
                now=ts,
            )
            if dim_update_rows:
                await update_existing_vessel_dimensions(
                    session,
                    dim_update_rows,
                    now=ts,
                )
            if retire_mmsi_list:
                await retire_vessels(
                    session,
                    retire_mmsi_list,
                    now=ts,
                )
            if clear_imo_mmsi_list:
                await clear_vessel_imos(
                    session,
                    clear_imo_mmsi_list,
                    now=ts,
                )
            await session.commit()
            return counts

    return await run_with_deadlock_retry(
        _attempt,
        max_attempts=max_attempts,
        label="flush_vessels_and_positions",
    )

