"""Count each ship once: mark every record whose ship was heard later under another MMSI.

Records that are only probably the same ship are marked too. An IMO number belongs to one hull,
both records have a matching size, and they were never heard at the same time, so counting both
is almost surely wrong. The older record stays on the map and in search; only counts skip it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import settings
from app.database import async_session
from app.models import Vessel, VesselIdentity
from app.services.hull_identity import load_hull
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

_RUN_EVERY_S = 15 * 60
_STARTUP_DELAY_S = 20
_MAX_LOGGED = 50
_NEVER = datetime.min.replace(tzinfo=timezone.utc)
_WRITE_BATCH = 100  # The AIS writer updates the same rows all the time


class Replacement(NamedTuple):
    mmsi: int  # the record heard last
    sure: bool


def is_latest_record(vessel_model: Any):
    """SQLAlchemy WHERE predicate for queries that count ships or their oil."""
    return vessel_model.superseded_by_mmsi.is_(None)


def of_shown_ship(mmsi_column: Any):
    """SQLAlchemy WHERE predicate for rows about a ship that is shown. The detectors no longer look at a
    ship that is not, so a row such as an open AIS gap would stay as it was."""
    return mmsi_column.in_(select(Vessel.mmsi).where(commercial_tanker_filter(Vessel)))


async def _find_tracked(session: AsyncSession, mmsis: list[int]) -> set[int]:
    """Those that the counts would include."""
    query = select(Vessel.mmsi).where(
        Vessel.mmsi.in_(mmsis), Vessel.ship_type.in_(settings.AIS_TANKER_TYPES), commercial_tanker_filter(Vessel)
    )
    return set((await session.execute(query)).scalars().all())


async def find_replaced_records(session: AsyncSession) -> dict[int, Replacement]:
    """``{old MMSI: the record that replaced it}``, from ships whose records share an IMO number.

    A record that replaces another is never replaced itself. When in doubt a record stays counted.
    """
    own, other, other_vessel = aliased(VesselIdentity), aliased(VesselIdentity), aliased(Vessel)
    shares_imo = (
        select(own.mmsi)
        .join(other, (other.imo == own.imo) & (other.mmsi != own.mmsi))
        .join(other_vessel, other_vessel.mmsi == other.mmsi)
        .where(own.imo > 0)
    )
    rows = (await session.execute(select(Vessel).where(Vessel.mmsi.in_(shares_imo)))).scalars().all()
    # Newest first, so that the answer does not depend on the order of the rows
    candidates = sorted(rows, key=lambda v: (v.last_seen or _NEVER, v.mmsi), reverse=True)
    tracked = await _find_tracked(session, [vessel.mmsi for vessel in candidates]) if candidates else set()
    newest_first = [vessel.mmsi for vessel in candidates]

    replaced: dict[int, Replacement] = {}
    grouped: set[int] = set()
    kept_apart: list[int] = []
    for vessel in candidates:
        if vessel.mmsi in grouped:
            continue
        hull = await load_hull(session, vessel)
        members = [mmsi for mmsi in newest_first if mmsi in hull.mmsis]
        if len(members) < 2 or grouped & set(members):
            grouped.add(vessel.mmsi)
            kept_apart.append(vessel.mmsi)
            continue
        grouped.update(members)
        # A new record without a ship type yet is not in the counts, so it can't stand for the ship
        latest = next((mmsi for mmsi in members if mmsi in tracked), members[0])
        for mmsi in members[members.index(latest) + 1 :]:
            replaced[mmsi] = Replacement(latest, not hull.probable & {mmsi, latest})
    if kept_apart:
        logger.info(
            f"{len(kept_apart)} records share an IMO number with another one but are counted as separate ships: "
            f"{sorted(kept_apart)[:_MAX_LOGGED]}"
        )
    return replaced


async def _write(changes: list[tuple[int, Optional[Replacement]]]) -> None:
    async def write() -> None:
        async with async_session() as session:
            for mmsi, new in changes:
                values = {"superseded_by_mmsi": new and new.mmsi, "superseded_surely": new and new.sure}
                await session.execute(update(Vessel).where(Vessel.mmsi == mmsi).values(**values))
            await session.commit()

    await run_with_deadlock_retry(write, label="mark_replaced_ship_records")


async def mark_replaced_records() -> tuple[dict[int, Replacement], int]:
    """Write the marks that changed, and clear those that no longer hold. Returns all marks and the number written."""
    async with async_session() as session:
        replaced = await find_replaced_records(session)
        columns = (Vessel.mmsi, Vessel.superseded_by_mmsi, Vessel.superseded_surely)
        rows = (await session.execute(select(*columns).where(Vessel.superseded_by_mmsi.isnot(None)))).all()
    marked = {mmsi: Replacement(latest, sure) for mmsi, latest, sure in rows}
    changes = [
        (mmsi, replaced.get(mmsi))
        for mmsi in sorted(marked.keys() | replaced.keys())  # In the order other writers lock rows
        if marked.get(mmsi) != replaced.get(mmsi)
    ]
    for start in range(0, len(changes), _WRITE_BATCH):
        await _write(changes[start : start + _WRITE_BATCH])
    return replaced, len(changes)


class ShipRecordMarker:
    async def run_periodic(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        while True:
            try:
                await self.mark()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(
                    f"Marking replaced ship records failed, so counts use the marks of the last good run, "
                    f"or count every record if there was none: {type(e).__name__}: {e}"
                )
            await asyncio.sleep(_RUN_EVERY_S)

    async def mark(self) -> None:
        started = time.time()
        replaced, written = await mark_replaced_records()
        probable = sorted(mmsi for mmsi, replacement in replaced.items() if not replacement.sure)
        logger.info(
            f"{len(replaced)} records belong to a ship heard later under another MMSI and are not counted, "
            f"{len(probable)} of them only probably: {probable[:_MAX_LOGGED]}. {written} marks changed, in {time.time() - started:.1f}s"
        )
