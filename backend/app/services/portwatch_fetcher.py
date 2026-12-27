"""IMF PortWatch chokepoint daily transit fetcher.

Fetches satellite-AIS daily transit counts and capacity estimates from the
public IMF PortWatch ArcGIS FeatureServer (no API key required) and upserts
them into portwatch_chokepoint_daily. Only when PortWatch published something new (portwatch_client.py).
"""

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models.chokepoint import PortWatchChokepointDaily
from app.services.portwatch_client import STRAITS_TABLE, fetch_rows, is_up_to_date, published_at

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 6 * 60 * 60
LOOKBACK_DAYS = 400
PAGE_SIZE = 10_000  # The most that PortWatch gives at once from this table
_FIELDS = "portid,portname,date,n_total,n_tanker,n_cargo,n_container,capacity_tanker,capacity"


def _parse_arcgis_date(val) -> Optional[date]:
    """Convert an ArcGIS epoch-ms timestamp or ISO string into a Python date."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val / 1000.0, tz=timezone.utc).date()
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00")).date()
        except ValueError:
            try:
                return date.fromisoformat(val[:10])
            except ValueError:
                return None
    return None


def _parse_portwatch_feature(attrs: dict, asked_at: Optional[datetime] = None) -> Optional[dict]:
    """Normalize one ArcGIS feature attributes dict into a DB row dict."""
    portid = (attrs.get("portid") or "").strip()
    portname = (attrs.get("portname") or "").strip()
    row_date = _parse_arcgis_date(attrs.get("date"))
    if not portid or not portname or row_date is None:
        return None

    n_tanker = int(attrs.get("n_tanker") or 0)
    n_container = int(attrs.get("n_container") or 0)
    n_cargo = int(
        attrs.get("n_cargo")
        or (int(attrs.get("n_dry_bulk") or 0) + int(attrs.get("n_general_cargo") or 0) + int(attrs.get("n_roro") or 0))
    )
    n_total = int(attrs.get("n_total") or (n_tanker + n_cargo + n_container))

    cap_tanker = attrs.get("capacity_tanker")
    cap_total = attrs.get("capacity") if attrs.get("capacity") is not None else attrs.get("capacity_total")

    return {
        "portid": portid,
        "date": row_date,
        "portname": portname,
        "n_total": n_total,
        "n_tanker": n_tanker,
        "n_cargo": n_cargo,
        "n_container": n_container,
        "capacity_tanker": float(cap_tanker) if cap_tanker is not None else None,
        "capacity_total": float(cap_total) if cap_total is not None else None,
        "updated_at": asked_at or datetime.now(timezone.utc),
    }


# The price model adds up the tankers of all these, so a new chokepoint must not join them unnoticed
PRICE_MODEL_PORTIDS = tuple(f"chokepoint{i}" for i in range(1, 16))
# Bohai, Sunda, Makassar, Yucatan and Mindoro. Left out: the places that almost no oil passes
# (Ombai, Torres, Magellan, Windward, Mona, Balabac, Bering and Kerch)
CHOKEPOINT_PORTIDS = PRICE_MODEL_PORTIDS + tuple(f"chokepoint{i}" for i in (17, 19, 20, 22, 27))


class PortWatchFetcher:
    """Periodic fetcher for IMF PortWatch Daily Chokepoints Data."""

    async def run_periodic(self):
        """Fetch PortWatch data on startup and then every 6 hours."""
        await asyncio.sleep(15)
        while True:
            try:
                await self.fetch_and_store()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"IMF PortWatch fetch error: {type(e).__name__}: {e}")
                await asyncio.sleep(10 * 60)
                continue
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def fetch_and_store(self, lookback_days: Optional[int] = None) -> int:
        """Store the daily rows of all straits, all or nothing. Returns the number of rows.

        Without ``lookback_days`` only when PortWatch has something new.
        """
        # Stored as the time of the rows, so that news that comes during the fetch is not missed
        asked_at = datetime.now(timezone.utc)
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            if lookback_days is None:
                published = await published_at(client, STRAITS_TABLE)
                async with async_session() as session:
                    if await is_up_to_date(session, PortWatchChokepointDaily, CHOKEPOINT_PORTIDS, published):
                        logger.info(f"IMF PortWatch: nothing new since {published:%Y-%m-%d %H:%M} UTC.")
                        return 0
            since = asked_at.date() - timedelta(days=lookback_days or LOOKBACK_DAYS)
            found = await fetch_rows(client, STRAITS_TABLE, CHOKEPOINT_PORTIDS, since, _FIELDS, PAGE_SIZE)

        parsed = (_parse_portwatch_feature(attributes, asked_at) for attributes in found)
        batch = list({(row["portid"], row["date"]): row for row in parsed if row is not None}.values())
        if not batch:
            logger.warning("IMF PortWatch returned 0 rows.")
            return 0

        async with async_session() as session:
            chunk_size = 1000
            for i in range(0, len(batch), chunk_size):
                chunk = batch[i : i + chunk_size]
                stmt = pg_insert(PortWatchChokepointDaily).values(chunk)
                upsert = stmt.on_conflict_do_update(
                    index_elements=["portid", "date"],
                    set_={
                        "portname": stmt.excluded.portname,
                        "n_total": stmt.excluded.n_total,
                        "n_tanker": stmt.excluded.n_tanker,
                        "n_cargo": stmt.excluded.n_cargo,
                        "n_container": stmt.excluded.n_container,
                        "capacity_tanker": stmt.excluded.capacity_tanker,
                        "capacity_total": stmt.excluded.capacity_total,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
                await session.execute(upsert)
            await session.commit()

        logger.info(f"IMF PortWatch: upserted {len(batch)} daily chokepoint rows.")
        return len(batch)
