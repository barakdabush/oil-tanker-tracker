"""Whether we can hear a port at all: a port with 0 ships is only empty when a ship was heard near it.

Every ship counts here, river barges too, as this is about our reception and not about the market.
"""

from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

LIVE_RECENCY = timedelta(hours=48)  # A ship counts as there now for this long after its last report
NEAR_KM = 50

_LAST_REPORTS = """
    SELECT last_lat AS latitude, last_lon AS longitude FROM vessels
    WHERE last_seen >= :since AND last_seen <= :until AND last_lat IS NOT NULL AND last_lon IS NOT NULL
"""
_STORED_POSITIONS = "SELECT latitude, longitude FROM vessel_positions WHERE time >= :since AND time < :until"


def _heard_ports_sql(reports: str):
    # Rounded to about 1 km: the reports are read once, and few places are left to compare with the ports
    return text(f"""
        WITH heard AS MATERIALIZED (
            SELECT DISTINCT ROUND(latitude * 100) / 100 AS lat, ROUND(longitude * 100) / 100 AS lon FROM ({reports}) r
        )
        SELECT p.id FROM ports p
        WHERE p.id = ANY(:port_ids) AND EXISTS (
            SELECT 1 FROM heard h
            WHERE h.lat BETWEEN p.latitude - 1 AND p.latitude + 1
              AND 2 * 6371 * ASIN(LEAST(1, SQRT(
                    POWER(SIN(RADIANS(h.lat - p.latitude) / 2), 2)
                    + COS(RADIANS(h.lat)) * COS(RADIANS(p.latitude)) * POWER(SIN(RADIANS(h.lon - p.longitude) / 2), 2)
                  ))) <= :near_km
        )
    """)


_HEARD_NOW = _heard_ports_sql(_LAST_REPORTS)
_HEARD_BEFORE = _heard_ports_sql(_STORED_POSITIONS)


async def _silent_ports(db: AsyncSession, query, port_ids: Iterable[int], until: datetime) -> set[int]:
    asked = set(port_ids)
    if not asked:
        return set()
    params = {"port_ids": sorted(asked), "since": until - LIVE_RECENCY, "until": until, "near_km": NEAR_KM}
    return asked - set((await db.execute(query, params)).scalars().all())


async def silent_ports_now(db: AsyncSession, port_ids: Iterable[int], now: datetime) -> set[int]:
    """Those of ``port_ids`` (ports with 0 ships) where no ship was last heard within 50 km in the past 48 hours."""
    return await _silent_ports(db, _HEARD_NOW, port_ids, now)


async def silent_ports_before(db: AsyncSession, port_ids: Iterable[int], moment: datetime) -> set[int]:
    """The same for a moment in the past, from the stored positions of the 48 hours before it."""
    return await _silent_ports(db, _HEARD_BEFORE, port_ids, moment)
