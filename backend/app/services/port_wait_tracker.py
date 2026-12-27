"""Finished anchorage waits: one `port_berthings` row per tanker port call.

The wait of a call runs from the ship's arrival in the port area (the start of its
first in-port interval: at anchor or at berth) to its first berth. It is final, and
written, as soon as the ship berths. Calls are grouped as in `app.utils.port_calls`, so
short breaks (AIS gaps, a speed blip, shifting anchorage) do not restart the clock.

Rows are keyed by (mmsi, port, berth start), so re-running over the same history never
counts a ship twice. Daily and 7-day figures are aggregated from these rows by the API,
bucketed by the UTC day of the berth.

The interval log starts on the day the classifier was deployed: ships already in port
then have no arrival. Berths before `history_handover()` (a week after the log starts)
are therefore rebuilt from stored positions instead (`app.services.port_berthing_replay`).
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import PortBerthing, VesselStateHistory
from app.services.state_intervals import load_state_intervals
from app.utils.port_calls import BERTHED_STATE, Berthing, find_berthings
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
LIVE_LOOKBACK = timedelta(days=2)
UPSERT_BATCH = 1000
# Intervals this far before a berth are read so a long wait's arrival is found.
WAIT_CONTEXT = timedelta(days=21)
MMSI_CHUNK = 300
# Berths this long after the interval log starts are recorded from it; earlier ones are replayed.
HISTORY_WARMUP = timedelta(days=7)


async def history_handover(session) -> datetime | None:
    """Midnight UTC from which berthings come from the interval log (None: no log yet)."""
    first = (await session.execute(select(func.min(VesselStateHistory.started_at)))).scalar()
    if first is None:
        return None
    day = (first + HISTORY_WARMUP).astimezone(timezone.utc).date()
    return datetime.combine(day, datetime.min.time(), timezone.utc)


def berthing_row(mmsi: int, b: Berthing, source: str = "history") -> dict:
    return {
        "mmsi": mmsi,
        "port_id": b.port_id,
        "arrival_time": b.arrival_time,
        "berth_start": b.berth_start,
        "wait_hours": round(b.wait_hours, 2),
        "arrival_known": b.arrival_known,
        "source": source,
    }


async def upsert_berthings(session, rows: list[dict]) -> int:
    """Insert berthings; on a repeat, keep the earlier arrival (a later run may read further back)."""
    for i in range(0, len(rows), UPSERT_BATCH):
        stmt = pg_insert(PortBerthing).values(rows[i : i + UPSERT_BATCH])
        stmt = stmt.on_conflict_do_update(
            constraint="uq_port_berthings_berth",
            set_={
                "arrival_time": stmt.excluded.arrival_time,
                "wait_hours": stmt.excluded.wait_hours,
                "arrival_known": stmt.excluded.arrival_known,
                "source": stmt.excluded.source,
            },
            where=stmt.excluded.arrival_time < PortBerthing.arrival_time,
        )
        await session.execute(stmt)
    return len(rows)


# Port wait index (ML feature `avg_port_wait_hours`)
INDEX_WINDOW = timedelta(days=7)
INDEX_MIN_CALLS_PER_PORT = 5
INDEX_MIN_PORTS = 5

_WITH_BARGES = "TRUE"
_WITHOUT_BARGES = f"mmsi IN (SELECT v.mmsi FROM vessels v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE})"
_PORT_WAIT_INDEX_SQL = """
    WITH per_port AS (
        SELECT port_id, AVG(wait_hours) AS mean_wait
        FROM port_berthings
        WHERE arrival_known AND berth_start >= :window_start AND berth_start < :window_end AND {ships}
        GROUP BY port_id
        HAVING COUNT(*) >= :min_calls
    )
    SELECT COUNT(*) AS ports, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY mean_wait) AS median_wait
    FROM per_port
"""


async def port_wait_index_hours(session, day_end: datetime, shown_ships_only: bool = False) -> float | None:
    """Typical finished wait across ports, for the 7 days up to `day_end`.

    Includes river barges by default, unlike everything that is shown: the price model was trained on such values.
    That changes together with the model (docs/inland-barges.md).

    Each port's mean finished wait over the window (ports with at least
    `INDEX_MIN_CALLS_PER_PORT` calls of known arrival), then the median across ports, so
    every port counts once however many calls it handles, and a change in which regions
    the AIS feeds hear moves it far less than a call-weighted mean. None when fewer than
    `INDEX_MIN_PORTS` ports qualify: too little coverage to speak for ports in general.
    """
    row = (
        await session.execute(
            text(_PORT_WAIT_INDEX_SQL.format(ships=_WITHOUT_BARGES if shown_ships_only else _WITH_BARGES)),
            {
                "window_start": day_end - INDEX_WINDOW,
                "window_end": day_end,
                "min_calls": INDEX_MIN_CALLS_PER_PORT,
            },
        )
    ).one()
    if row.ports < INDEX_MIN_PORTS or row.median_wait is None:
        return None
    return round(float(row.median_wait), 2)


class PortWaitTracker:
    """Records each new berthing with its finished wait."""

    async def run_periodic(self):
        """Refresh every 10 minutes, after the state classifier has had a first pass."""
        await asyncio.sleep(90)
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Port wait tracking error: {type(e).__name__}: {e}")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def refresh(self, since: datetime | None = None) -> int:
        """Upsert berthings whose berth started since `since` (default: 2 days, or all of the log on the first run).

        Never earlier than `history_handover()`: those days belong to the position replay.
        """
        started = time.time()
        async with async_session() as session:
            handover = await history_handover(session)
            if handover is None:
                return 0
            if since is None:
                has_rows = (
                    await session.execute(select(PortBerthing.id).where(PortBerthing.source == "history").limit(1))
                ).first() is not None
                since = datetime.now(timezone.utc) - LIVE_LOOKBACK if has_rows else handover
            since = max(since, handover)
            mmsis = await self._berthed_mmsis(session, since)

        written = 0
        for i in range(0, len(mmsis), MMSI_CHUNK):
            async with async_session() as session:
                written += await self._refresh_chunk(session, mmsis[i : i + MMSI_CHUNK], since)
                await session.commit()

        logger.info(f"Port waits in {time.time() - started:.1f}s since {since:%Y-%m-%d %H:%M}: {written} berthings")
        return written

    @staticmethod
    async def _berthed_mmsis(session, since: datetime) -> list[int]:
        rows = await session.execute(
            select(VesselStateHistory.mmsi)
            .where(
                and_(
                    VesselStateHistory.state == BERTHED_STATE,
                    VesselStateHistory.port_id.isnot(None),
                    VesselStateHistory.started_at >= since,
                )
            )
            .distinct()
        )
        return list(rows.scalars().all())

    async def _refresh_chunk(self, session, mmsis: list[int], since: datetime) -> int:
        intervals = await load_state_intervals(session, mmsis, since - WAIT_CONTEXT)
        rows = [
            berthing_row(mmsi, b)
            for mmsi, ivs in intervals.items()
            for b in find_berthings(ivs)
            if b.berth_start >= since
        ]
        return await upsert_berthings(session, rows)
