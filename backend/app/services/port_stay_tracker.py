"""Works out since when each ship lies in a port, also when we did not hear it for a while (`app/utils/port_stays.py`).

From `vessel_state_history`, whose own columns stay what we heard, it fills:

- the `lying_*` columns of that table and of `vessels`: since when a ship lies there, and where it was in a silence;
- `port_stays`: the visits, for the waits and the time in port that we show.

`port_calls` and `port_berthings` are not touched. Cargo events and the port wait of the price model come from them.

The first run goes through the ships in small steps, and waits while the server is busy. After that only ships whose state
changed are done, and four times a day those of the last three days. All of it can be made again from the history.
"""

import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from sqlalchemy import bindparam, delete, insert, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import DataRepair, PortStay, Vessel, VesselStateHistory
from app.services.data_checks.runner import busy_reason
from app.services.port_wait_tracker import history_handover
from app.services.vessel_writer import run_with_deadlock_retry
from app.types.port_stays import HeardInterval, Lying, Stay
from app.utils.port_calls import IN_PORT_STATES
from app.utils.port_stays import find_lying, find_stays

logger = logging.getLogger(__name__)

# Raise it when app/utils/port_stays.py gives other results: all ships are then done again
CALCULATION = 1
REPAIR = "port_stays"
RUN_INTERVAL_SECONDS = 5 * 60
STARTUP_DELAY_SECONDS = 60
SWEEP_EVERY = timedelta(hours=6)
SWEEP_LOOKBACK = timedelta(days=3)
OVERLAP = timedelta(minutes=10)
CONTEXT = timedelta(days=45)
MMSI_CHUNK = 100
PAUSE_SECONDS = 0.5
BUSY_PAUSE_SECONDS = 60


# Only a ship that is still in the state that was read: the classifier can have changed it meanwhile
_COPY_TO_SHIPS = text("""
    UPDATE vessels v SET lying_since = h.lying_since, lying_since_known = h.lying_since_known
    FROM vessel_state_history h
    WHERE h.mmsi = v.mmsi AND h.ended_at IS NULL AND h.state = v.operational_state AND h.port_id = v.current_port_id
      AND v.mmsi = ANY(:mmsis) AND (v.lying_since, v.lying_since_known) IS DISTINCT FROM (h.lying_since, h.lying_since_known)
""")


async def stays_are_ready(session: AsyncSession) -> bool:
    """Whether all ships were done with the present calculation."""
    return await session.get(DataRepair, (REPAIR, str(CALCULATION))) is not None


async def _changed_ships(session: AsyncSession, since: Optional[datetime]) -> list[int]:
    """Ships with a stay that began or ended after ``since`` (None: all), and ships in port that are not done yet."""
    history = select(VesselStateHistory.mmsi).where(
        VesselStateHistory.state.in_(IN_PORT_STATES), VesselStateHistory.port_id.isnot(None)
    )
    if since is not None:
        history = history.where(or_(VesselStateHistory.started_at >= since, VesselStateHistory.ended_at >= since))
    new = select(Vessel.mmsi).where(Vessel.operational_state.in_(IN_PORT_STATES), Vessel.lying_since.is_(None))
    ships = set((await session.execute(history.distinct())).scalars()) | set((await session.execute(new)).scalars())
    return sorted(ships)


async def _load_history(session: AsyncSession, mmsis: Sequence[int], since: datetime) -> dict[int, list]:
    row = VesselStateHistory
    query = select(
        row.id, row.mmsi, row.state, row.port_id, row.started_at, row.ended_at, row.start_lat, row.start_lon,
        row.lying_port_id, row.lying_state, row.lying_since, row.lying_since_known,
    ).where(row.mmsi.in_(mmsis), or_(row.ended_at.is_(None), row.ended_at >= since)).order_by(row.mmsi, row.started_at)
    ships = defaultdict(list)
    for found in (await session.execute(query)).all():
        ships[found.mmsi].append(found)
    return ships


def _heard(rows: list) -> list[HeardInterval]:
    """A state that was never closed ends where the next one begins."""
    ends = [row.ended_at or following.started_at for row, following in zip(rows, rows[1:])] + [rows[-1].ended_at]
    return [
        HeardInterval(row.state, row.port_id, row.started_at, end, row.start_lat, row.start_lon)
        for row, end in zip(rows, ends)
    ]


def _stored_lying(row) -> Optional[Lying]:
    if row.lying_since is None:
        return None
    return Lying(row.lying_port_id or row.port_id, row.lying_state or row.state, row.lying_since, row.lying_since_known)


def _changed_rows(rows: list, lying: list[Optional[Lying]]) -> list[dict]:
    changed = []
    for row, found in zip(rows, lying):
        silent = found is not None and row.state not in IN_PORT_STATES
        values = {
            "lying_port_id": found.port_id if silent else None, "lying_state": found.state if silent else None,
            "lying_since": found and found.since, "lying_since_known": found and found.since_known,
        }
        if any(getattr(row, name) != value for name, value in values.items()):
            changed.append({"row_id": row.id, **{f"new_{name}": value for name, value in values.items()}})
    return changed


async def _store_lying(session: AsyncSession, mmsis: Sequence[int], changed: list[dict]) -> None:
    if changed:
        table = VesselStateHistory.__table__
        names = ("lying_port_id", "lying_state", "lying_since", "lying_since_known")
        statement = update(table).where(table.c.id == bindparam("row_id")).values(
            {name: bindparam(f"new_{name}") for name in names}
        )
        await (await session.connection()).execute(statement, changed)
    await session.execute(_COPY_TO_SHIPS, {"mmsis": list(mmsis)})


async def _do_ships(mmsis: Sequence[int], now: datetime, handover: datetime) -> int:
    """Work out the stays of these ships again. Returns how many visits were stored."""
    async with async_session() as session:
        history = await _load_history(session, mmsis, now - CONTEXT)
        changed, stays, begins = [], [], {}
        for mmsi, heard_rows in history.items():
            heard = _heard(heard_rows)
            lying = find_lying(heard, _stored_lying(heard_rows[0]))
            changed += _changed_rows(heard_rows, lying)
            begins[mmsi], visits = _complete_visits(heard, now, handover)
            stays += [_row(mmsi, stay) for stay in visits]
        await _store_lying(session, mmsis, changed)
        for mmsi, begin in begins.items():
            await session.execute(delete(PortStay).where(PortStay.mmsi == mmsi, PortStay.berth_start >= begin))
        if stays:
            await session.execute(insert(PortStay), stays)
        await session.commit()
    return len(stays)


def _complete_visits(heard: list[HeardInterval], now: datetime, handover: datetime) -> tuple[datetime, list[Stay]]:
    """The visits that were read from their start, and the moment from which they replace the stored ones."""
    visits = find_stays(heard, now)
    begin = handover
    if heard[0].started_at < now - CONTEXT and visits and visits[0].arrival_time == heard[0].started_at:
        begin = max(begin, visits[0].departure_time or now)
        visits = visits[1:]
    return begin, [visit for visit in visits if visit.berth_start >= begin]


def _row(mmsi: int, stay: Stay) -> dict:
    return {"mmsi": mmsi, "wait_hours": stay.wait_hours, **stay._asdict()}


class PortStayTracker:
    def __init__(self) -> None:
        self._last_run: Optional[datetime] = None
        self._last_sweep: Optional[datetime] = None

    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Working out the port stays failed")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def run_once(self) -> int:
        """All ships until that is finished once, then only those with a change."""
        started, now = time.monotonic(), datetime.now(timezone.utc)
        async with async_session() as session:
            handover = await history_handover(session)
            if handover is None:
                return 0
            ready = await stays_are_ready(session)
            sweep = self._last_sweep is None or now - self._last_sweep >= SWEEP_EVERY
            since = None if not ready else now - SWEEP_LOOKBACK if sweep else self._last_run - OVERLAP
            mmsis = await _changed_ships(session, since)
        stored = 0
        for n in range(0, len(mmsis), MMSI_CHUNK):
            chunk = mmsis[n : n + MMSI_CHUNK]
            while not ready and (reason := busy_reason()):
                logger.info(f"Port stays: {len(mmsis) - n} ships wait, {reason}")
                await asyncio.sleep(BUSY_PAUSE_SECONDS)
            stored += await run_with_deadlock_retry(
                lambda chunk=chunk: _do_ships(chunk, datetime.now(timezone.utc), handover), label="port_stay_tracker"
            )
            await asyncio.sleep(PAUSE_SECONDS)
        if not ready:
            async with async_session() as session:
                session.add(DataRepair(name=REPAIR, part=str(CALCULATION), rows_changed=stored))
                await session.commit()
        self._last_run = now
        if since is None or sweep:
            self._last_sweep = now
            logger.info(f"Port stays of {len(mmsis)} ships in {time.monotonic() - started:.0f}s: {stored} visits")
        return stored
