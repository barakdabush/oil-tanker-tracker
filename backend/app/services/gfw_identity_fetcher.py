"""Past names and MMSIs of ships in STS events, from Global Fishing Watch.

Our own record starts when we first heard a ship; theirs goes back to 2012. Free for
non-commercial use, with the same ``GFW_API_TOKEN`` as the satellite detections.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import STSEvent, Vessel
from app.services.identity_log import save_identities
from app.utils.mmsi_mid import is_valid_imo

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://gateway.api.globalfishingwatch.org/v3/vessels/search"
_DATASET = "public-global-vessel-identity:latest"
_EVENT_PERIOD = timedelta(days=90)
_REFRESH_AFTER = timedelta(days=1)
_RUN_EVERY_S = 3600
_PAUSE_S = 1.0  # Between ships
_MIN_MESSAGES = 100  # Fewer is usually a garbled MMSI
_MAX_MMSIS = 20  # An IMO sent by more ships than this is a placeholder


def parse_identities(payload: dict, imo: int) -> list[dict]:
    """One row per MMSI and name that Global Fishing Watch knows for this IMO number."""
    periods: dict[tuple[int, str], tuple[datetime, datetime]] = {}
    for entry in payload.get("entries") or []:
        for seen in [*(entry.get("selfReportedInfo") or []), *(entry.get("registryInfo") or [])]:
            messages = seen.get("messagesCounter")
            start, end = seen.get("transmissionDateFrom"), seen.get("transmissionDateTo")
            if str(seen.get("imo")) != str(imo) or not str(seen.get("ssvid") or "").isdigit() or not start or not end:
                continue
            if messages is not None and messages < _MIN_MESSAGES:
                continue
            key = (int(seen["ssvid"]), (seen.get("shipname") or "").strip()[:255])
            first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
            known = periods.get(key, (first, last))
            periods[key] = (min(first, known[0]), max(last, known[1]))
    if len({mmsi for mmsi, _ in periods}) > _MAX_MMSIS:
        return []
    return [
        {"mmsi": mmsi, "imo": imo, "name": name, "source": "gfw", "first_seen": first, "last_seen": last}
        for (mmsi, name), (first, last) in sorted(periods.items())
    ]


async def _sts_imos(session: AsyncSession, since: datetime) -> list[int]:
    rows = await session.execute(
        select(Vessel.imo)
        .join(STSEvent, or_(STSEvent.vessel_a_mmsi == Vessel.mmsi, STSEvent.vessel_b_mmsi == Vessel.mmsi))
        .where(STSEvent.start_time >= since, STSEvent.status != "dismissed", Vessel.imo.isnot(None))
        .distinct()
    )
    return sorted(imo for imo in rows.scalars().all() if is_valid_imo(imo))


class GfwIdentityFetcher:
    """Looks up each ship once a day; new ships within the hour."""

    def __init__(self) -> None:
        self._looked_up: dict[int, datetime] = {}

    async def run_periodic(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                await self.fetch_and_store()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Global Fishing Watch identity lookup failed: {type(e).__name__}: {e}")
            await asyncio.sleep(_RUN_EVERY_S)

    async def fetch_and_store(self) -> int:
        """Returns how many ships were looked up."""
        token = (settings.GFW_API_TOKEN or "").strip()
        if not token:
            return 0
        now = datetime.now(timezone.utc)
        async with async_session() as session:
            imos = await _sts_imos(session, now - _EVENT_PERIOD)
        due = [imo for imo in imos if now - self._looked_up.get(imo, now - _REFRESH_AFTER) >= _REFRESH_AFTER]
        async with httpx.AsyncClient(timeout=30.0, headers={"Authorization": f"Bearer {token}"}) as client:
            for done, imo in enumerate(due):
                reply = await client.get(_SEARCH_URL, params={"query": str(imo), "datasets[0]": _DATASET, "limit": 50})
                if reply.status_code in (401, 403, 429):
                    logger.warning(f"Global Fishing Watch refused an identity lookup ({reply.status_code}); trying again later")
                    return done
                reply.raise_for_status()
                async with async_session() as session:
                    await save_identities(session, parse_identities(reply.json(), imo))
                    await session.commit()
                self._looked_up[imo] = now
                await asyncio.sleep(_PAUSE_S)
        if due:
            logger.info(f"Looked up past identities of {len(due)} ships at Global Fishing Watch")
        return len(due)
