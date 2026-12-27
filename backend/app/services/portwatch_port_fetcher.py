"""IMF PortWatch per-port daily tanker volumes fetcher.

For every port mapped to a PortWatch port (`ports.portwatch_portid`), fetches daily
tanker port calls and tanker import / export volumes (metric tonnes) from the public
IMF PortWatch ArcGIS FeatureServer (no API key) and upserts them into
`portwatch_port_daily`. PortWatch publishes with about a week of lag and revises
recent days, so the last few weeks are read again when it has something new (portwatch_client.py).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import Port, PortWatchPortDaily
from app.services.portwatch_client import PORTS_TABLE, fetch_rows, is_up_to_date, published_at
from app.services.portwatch_fetcher import _parse_arcgis_date

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 6 * 60 * 60
FIRST_RUN_LOOKBACK_DAYS = 180
REFRESH_LOOKBACK_DAYS = 45
PAGE_SIZE = 1000
OUT_FIELDS = "portid,portname,date,portcalls_tanker,import_tanker,export_tanker"


def parse_portwatch_port_feature(attrs: dict, asked_at: Optional[datetime] = None) -> Optional[dict]:
    """Normalize one Daily_Ports_Data feature into a `portwatch_port_daily` row."""
    portid = (attrs.get("portid") or "").strip()
    portname = (attrs.get("portname") or "").strip()
    row_date = _parse_arcgis_date(attrs.get("date"))
    if not portid or not portname or row_date is None:
        return None
    return {
        "portid": portid,
        "date": row_date,
        "portname": portname,
        "portcalls_tanker": int(attrs.get("portcalls_tanker") or 0),
        "import_tanker_t": float(attrs.get("import_tanker") or 0),
        "export_tanker_t": float(attrs.get("export_tanker") or 0),
        "updated_at": asked_at or datetime.now(timezone.utc),
    }


class PortWatchPortFetcher:
    """Periodic fetcher for IMF PortWatch Daily Ports Data (tanker volumes)."""

    async def run_periodic(self):
        """Fetch on startup and then every 6 hours."""
        await asyncio.sleep(45)
        while True:
            try:
                await self.fetch_and_store()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"IMF PortWatch ports fetch error: {type(e).__name__}: {e}")
                await asyncio.sleep(10 * 60)
                continue
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def fetch_and_store(self, lookback_days: Optional[int] = None) -> int:
        """Store the daily rows of every mapped port, all or nothing. Returns the number of rows.

        Without ``lookback_days`` only when PortWatch has something new.
        """
        # Stored as the time of the rows, so that news that comes during the fetch is not missed
        asked_at = datetime.now(timezone.utc)
        async with async_session() as session:
            portids = [
                pid
                for (pid,) in (
                    await session.execute(
                        select(Port.portwatch_portid).where(Port.portwatch_portid.isnot(None)).distinct()
                    )
                ).all()
            ]

        if not portids:
            logger.info("IMF PortWatch ports: no ports mapped to PortWatch, nothing to fetch.")
            return 0

        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            if lookback_days is None:
                published = await published_at(client, PORTS_TABLE)
                async with async_session() as session:
                    if await is_up_to_date(session, PortWatchPortDaily, portids, published):
                        logger.info(f"IMF PortWatch ports: nothing new since {published:%Y-%m-%d %H:%M} UTC.")
                        return 0
                    has_rows = (await session.execute(select(func.count()).select_from(PortWatchPortDaily))).scalar()
                lookback_days = REFRESH_LOOKBACK_DAYS if has_rows else FIRST_RUN_LOOKBACK_DAYS
            since = asked_at.date() - timedelta(days=lookback_days)
            found = await fetch_rows(client, PORTS_TABLE, portids, since, OUT_FIELDS, PAGE_SIZE)

        parsed = (parse_portwatch_port_feature(attributes, asked_at) for attributes in found)
        batch = list({(row["portid"], row["date"]): row for row in parsed if row is not None}.values())
        if not batch:
            logger.warning("IMF PortWatch ports returned 0 rows.")
            return 0

        async with async_session() as session:
            for i in range(0, len(batch), PAGE_SIZE):
                stmt = pg_insert(PortWatchPortDaily).values(batch[i : i + PAGE_SIZE])
                await session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["portid", "date"],
                        set_={
                            "portname": stmt.excluded.portname,
                            "portcalls_tanker": stmt.excluded.portcalls_tanker,
                            "import_tanker_t": stmt.excluded.import_tanker_t,
                            "export_tanker_t": stmt.excluded.export_tanker_t,
                            "updated_at": stmt.excluded.updated_at,
                        },
                    )
                )
            await session.commit()

        logger.info(f"IMF PortWatch ports: upserted {len(batch)} daily rows for {len(portids)} ports.")
        return len(batch)
