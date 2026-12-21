"""Finished anchorage waits: one `port_berthings` row per tanker port call.

The wait of a call runs from the ship's arrival in the port area (the start of its
first in-port interval: at anchor or at berth) to its first berth. It is final, and
written, as soon as the ship berths. Calls are grouped as in `app.utils.port_calls`, so
short breaks (AIS gaps, a speed blip, shifting anchorage) do not restart the clock.

Rows are keyed by (mmsi, port, berth start), so re-running over the same history never
counts a ship twice. Daily and 7-day figures are aggregated from these rows by the API,
bucketed by the UTC day of the berth.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import PortBerthing, VesselStateHistory
from app.services.state_intervals import load_state_intervals
from app.utils.port_calls import BERTHED_STATE, Berthing, find_berthings

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
LIVE_LOOKBACK = timedelta(days=2)
REBUILD_LOOKBACK = timedelta(days=60)
# Intervals this far before a berth are read so a long wait's arrival is found.
WAIT_CONTEXT = timedelta(days=21)
MMSI_CHUNK = 300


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
        """Upsert berthings whose berth started since `since` (default: 2 days, or 60 on the first run)."""
        started = time.time()
        async with async_session() as session:
            if since is None:
                has_rows = (await session.execute(select(PortBerthing.id).limit(1))).first() is not None
                since = datetime.now(timezone.utc) - (LIVE_LOOKBACK if has_rows else REBUILD_LOOKBACK)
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
            self._row(mmsi, b)
            for mmsi, ivs in intervals.items()
            for b in find_berthings(ivs)
            if b.berth_start >= since
        ]
        if not rows:
            return 0
        stmt = pg_insert(PortBerthing).values(rows)
        # A later run can read further back and find an earlier arrival: keep the longer wait.
        stmt = stmt.on_conflict_do_update(
            constraint="uq_port_berthings_berth",
            set_={
                "arrival_time": stmt.excluded.arrival_time,
                "wait_hours": stmt.excluded.wait_hours,
                "arrival_known": stmt.excluded.arrival_known,
            },
            where=stmt.excluded.arrival_time < PortBerthing.arrival_time,
        )
        await session.execute(stmt)
        return len(rows)

    @staticmethod
    def _row(mmsi: int, b: Berthing) -> dict:
        return {
            "mmsi": mmsi,
            "port_id": b.port_id,
            "arrival_time": b.arrival_time,
            "berth_start": b.berth_start,
            "wait_hours": round(b.wait_hours, 2),
            "arrival_known": b.arrival_known,
        }
