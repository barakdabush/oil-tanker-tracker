"""Clear impossible speeds that were stored before ingestion refused them (app.utils.geo.known_speed).

Runs once per worker start and changes nothing when there are none. Only the speed is cleared. Positions
older than 3 days are compressed; changing them would unpack them, so they stay and are read as unknown
(StoredSpeed, KNOWN_SPEED_SQL).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import not_, select, text, update

from app.database import async_session
from app.models import Vessel
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.geo import MAX_PLAUSIBLE_TANKER_SPEED_KNOTS

logger = logging.getLogger(__name__)

_STARTUP_DELAY_S = 10 * 60  # Until the old containers have stopped writing
_UNCOMPRESSED = timedelta(days=3)  # The compression policy of vessel_positions
_STEP = timedelta(hours=6)
_PAUSE_S = 1.0

_IMPOSSIBLE = not_(Vessel.last_speed.between(0, MAX_PLAUSIBLE_TANKER_SPEED_KNOTS))


async def _clear_ships() -> int:
    async def write() -> int:
        async with async_session() as session:
            found = (await session.execute(select(Vessel.mmsi).where(_IMPOSSIBLE).order_by(Vessel.mmsi))).scalars().all()
            for mmsi in found:  # In the order other writers lock rows. A new report may have come in between
                await session.execute(update(Vessel).where(Vessel.mmsi == mmsi, _IMPOSSIBLE).values(last_speed=None))
            await session.commit()
            return len(found)

    return await run_with_deadlock_retry(write, label="clear_impossible_speeds")


async def _clear_positions(start: datetime, end: datetime) -> int:
    # The times are written into the query, so that it is planned without the compressed chunks
    query = text(
        f"UPDATE vessel_positions SET speed = NULL WHERE time >= '{start.isoformat()}' AND time < '{end.isoformat()}' "
        f"AND speed NOT BETWEEN 0 AND {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS}".replace(":", r"\:")
    )
    async with async_session() as session:
        await session.execute(text("SET LOCAL statement_timeout = '20s'"))
        changed = (await session.execute(query)).rowcount
        await session.commit()
    return changed


async def clear_impossible_speeds(now: datetime | None = None) -> tuple[int, int]:
    """Returns how many ships and positions had their speed cleared."""
    now = now or datetime.now(timezone.utc)
    ships, positions = await _clear_ships(), 0
    start = now - _UNCOMPRESSED
    while start < now:
        positions += await _clear_positions(start, start + _STEP)
        start += _STEP
        await asyncio.sleep(_PAUSE_S)
    return ships, positions


class SpeedCleanup:
    async def run_once(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        try:
            ships, positions = await clear_impossible_speeds()
            logger.info(f"Impossible speeds cleared: {ships} ships, {positions} positions of the last 3 days")
        except Exception as e:
            logger.error(f"Clearing impossible speeds failed: {type(e).__name__}: {e}")
