"""IMF PortWatch per-port daily tanker volumes fetcher.

For every port mapped to a PortWatch port (`ports.portwatch_portid`), fetches daily
tanker port calls and tanker import / export volumes (metric tonnes) from the public
IMF PortWatch ArcGIS FeatureServer (no API key) and upserts them into
`portwatch_port_daily`. PortWatch publishes with about a week of lag and revises
recent days, so each run re-reads the last few weeks.
"""

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import Port, PortWatchPortDaily
from app.services.portwatch_fetcher import _parse_arcgis_date

logger = logging.getLogger(__name__)

PORTWATCH_PORTS_QUERY_URL = (
    "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services/"
    "Daily_Ports_Data/FeatureServer/0/query"
)
RUN_INTERVAL_SECONDS = 6 * 60 * 60
FIRST_RUN_LOOKBACK_DAYS = 180
REFRESH_LOOKBACK_DAYS = 45
PAGE_SIZE = 1000
OUT_FIELDS = "portid,portname,date,portcalls_tanker,import_tanker,export_tanker"


def parse_portwatch_port_feature(attrs: dict) -> Optional[dict]:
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
        "updated_at": datetime.now(timezone.utc),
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
        """Fetch daily rows for every mapped port and upsert them. Returns rows written."""
        async with async_session() as session:
            portids = [
                pid
                for (pid,) in (
                    await session.execute(
                        select(Port.portwatch_portid).where(Port.portwatch_portid.isnot(None)).distinct()
                    )
                ).all()
            ]
            if lookback_days is None:
                has_rows = (await session.execute(select(func.count()).select_from(PortWatchPortDaily))).scalar()
                lookback_days = REFRESH_LOOKBACK_DAYS if has_rows else FIRST_RUN_LOOKBACK_DAYS

        if not portids:
            logger.info("IMF PortWatch ports: no ports mapped to PortWatch, nothing to fetch.")
            return 0

        cutoff = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).date()
        rows: dict[tuple[str, date], dict] = {}
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            for portid in portids:
                for row in await self._fetch_port(client, portid, cutoff):
                    rows[(row["portid"], row["date"])] = row

        if not rows:
            logger.warning("IMF PortWatch ports returned 0 rows.")
            return 0

        batch = list(rows.values())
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

    async def _fetch_port(self, client: httpx.AsyncClient, portid: str, cutoff: date) -> list[dict]:
        """All rows for one port on or after `cutoff`, newest first, paging as needed."""
        out: list[dict] = []
        offset = 0
        while True:
            resp = await client.get(
                PORTWATCH_PORTS_QUERY_URL,
                params={
                    "where": f"portid='{portid}' AND date >= DATE '{cutoff.isoformat()}'",
                    "outFields": OUT_FIELDS,
                    "orderByFields": "date DESC",
                    "resultRecordCount": PAGE_SIZE,
                    "resultOffset": offset,
                    "f": "json",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if "error" in payload:
                logger.error(f"IMF PortWatch ports ArcGIS error ({portid}): {payload['error']}")
                return out
            features = payload.get("features") or []
            out.extend(
                row
                for row in (parse_portwatch_port_feature(f.get("attributes") or {}) for f in features)
                if row is not None and row["date"] >= cutoff
            )
            if not payload.get("exceededTransferLimit") or len(features) < PAGE_SIZE:
                return out
            offset += len(features)
