"""Reads the public tables of IMF PortWatch, with as few requests as possible.

PortWatch publishes about once a week. All its visitors share one limit per minute, which is often full, so we first ask
whether anything is new, ask for all places in one query, and wait a minute when it refuses.
"""

import asyncio
import logging
from datetime import date, datetime, timezone
from typing import Iterable, Optional, Sequence

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_SERVICES_URL = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services"
STRAITS_TABLE = "Daily_Chokepoints_Data"
PORTS_TABLE = "Daily_Ports_Data"
TOO_MANY_REQUESTS = 429
MAX_TRIES = 5
# It asks for 60 seconds. The refusals come in the same part of every minute, so each try must come in another part
WAIT_WHEN_REFUSED_SECONDS = 75


class PortWatchError(Exception):
    """PortWatch did not give a complete answer, so nothing may be stored."""


async def _get_json(client: httpx.AsyncClient, table: str, path: str, params: dict) -> dict:
    """One answer. PortWatch reports most errors inside an answer with status 200."""
    for tries_left in reversed(range(MAX_TRIES)):
        response = await client.get(f"{_SERVICES_URL}/{table}/FeatureServer/0{path}", params={**params, "f": "json"})
        if response.status_code != TOO_MANY_REQUESTS:
            response.raise_for_status()
            answer = response.json()
            error = answer.get("error")
            if not error:
                return answer
            if error.get("code") != TOO_MANY_REQUESTS:
                raise PortWatchError(f"{table}: {error}")
        if tries_left:
            logger.info(f"IMF PortWatch is busy ({table}), next try in {WAIT_WHEN_REFUSED_SECONDS}s")
            await asyncio.sleep(WAIT_WHEN_REFUSED_SECONDS)
    raise PortWatchError(f"{table}: too many requests, also after {MAX_TRIES} tries")


async def published_at(client: httpx.AsyncClient, table: str) -> Optional[datetime]:
    """When PortWatch last changed the data of this table. None: it does not say."""
    changed_ms = ((await _get_json(client, table, "", {})).get("editingInfo") or {}).get("dataLastEditDate")
    return datetime.fromtimestamp(changed_ms / 1000, tz=timezone.utc) if changed_ms else None


async def fetch_rows(
    client: httpx.AsyncClient, table: str, portids: Iterable[str], since: date, fields: str, page_size: int
) -> list[dict]:
    """The rows of all these places from ``since`` on. Raises when a page is missing."""
    places = ",".join(f"'{portid}'" for portid in portids)
    rows: list[dict] = []
    while True:
        page = await _get_json(client, table, "/query", {
            "where": f"portid IN ({places}) AND date >= DATE '{since.isoformat()}'",
            "outFields": fields,
            "orderByFields": "portid,date",
            "resultRecordCount": page_size,
            "resultOffset": len(rows),
        })
        found = page.get("features") or []
        rows.extend(feature.get("attributes") or {} for feature in found)
        if not found or not page.get("exceededTransferLimit"):
            return rows


async def is_up_to_date(session: AsyncSession, model, portids: Sequence[str], published: Optional[datetime]) -> bool:
    """Whether every place was stored after PortWatch last changed its data."""
    if published is None:
        return False
    query = select(model.portid, func.max(model.updated_at)).where(model.portid.in_(portids)).group_by(model.portid)
    stored = dict((await session.execute(query)).tuples().all())
    return all(portid in stored and stored[portid] > published for portid in portids)
