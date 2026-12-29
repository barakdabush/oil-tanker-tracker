"""The oil at sea as other screens show it: read from the stored oil-on-water estimate, never worked out again."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OilOnWaterSnapshot
from app.utils.oil_on_water import SILENT_STATES


async def load_latest_oil_snapshot(session: AsyncSession) -> Optional[OilOnWaterSnapshot]:
    query = select(OilOnWaterSnapshot).order_by(desc(OilOnWaterSnapshot.time)).limit(1)
    return (await session.execute(query)).scalar_one_or_none()


def _ships_and_mbbl(by_state: Optional[dict], *states: str) -> tuple[Optional[int], Optional[float]]:
    """None without a split by state (older snapshots). With one, a state that is not in it has no ships."""
    if by_state is None:
        return None, None
    parts = [by_state[state] for state in states if state in by_state]
    return sum(part["ships"] for part in parts), round(sum(part["bbl"] for part in parts) / 1e6, 2)


def summarize_oil_stock(snapshot: Optional[OilOnWaterSnapshot]) -> dict:
    """The total of a snapshot and the parts of it that the oil flow tiles show. Unknown is None."""
    by_state = snapshot.detail.get("by_state") if snapshot else None
    storage_ships, storage_mbbl = _ships_and_mbbl(by_state, "floating_storage")
    sailing_ships, sailing_mbbl = _ships_and_mbbl(by_state, "in_transit_laden")
    silent_ships, silent_mbbl = _ships_and_mbbl(by_state, *SILENT_STATES)
    return {
        "oil_on_water_as_of": snapshot.time.isoformat() if snapshot else None,
        "oil_on_water_mbbl": round(snapshot.total_bbl / 1e6, 2) if snapshot else None,
        "floating_storage_vessels": storage_ships,
        "floating_storage_mbbl": storage_mbbl,
        "in_transit_laden_vessels": sailing_ships,
        "in_transit_laden_mbbl": sailing_mbbl,
        "silent_vessels": silent_ships,
        "silent_mbbl": silent_mbbl,
    }
