"""When a calculation changed, so that a chart can mark the day and nobody reads a jump as news (RULES.md 3.3).

Each oil-on-water snapshot stores which version of a method it used. Older ones have none, which reads as NULL.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OilOnWaterSnapshot
from app.utils.cargo import CARGO_CALCULATION
from app.utils.port_zones import BARGES_HIDDEN_SINCE_RULE


async def _changed_at(db: AsyncSession, since: datetime, method: str, present: int) -> Optional[datetime]:
    """The first snapshot with version ``present`` or a later one; None if the time shown has no such step."""
    is_present = OilOnWaterSnapshot.detail[method].as_integer() >= present
    first_shown, first_present = (
        await db.execute(
            select(func.min(OilOnWaterSnapshot.time), func.min(OilOnWaterSnapshot.time).filter(is_present)).where(
                OilOnWaterSnapshot.time >= since
            )
        )
    ).one()
    return first_present if first_present is not None and first_present > first_shown else None


async def cargo_calculation_changed_at(db: AsyncSession, since: datetime) -> Optional[str]:
    changed = await _changed_at(db, since, "cargo_calculation", CARGO_CALCULATION)
    return changed.isoformat() if changed else None


async def barges_hidden_from(db: AsyncSession, since: datetime) -> Optional[date]:
    """The first day whose daily counts leave out river barges. The day before the change is counted again too."""
    changed = await _changed_at(db, since, "shown_ships_rule", BARGES_HIDDEN_SINCE_RULE)
    return changed.date() - timedelta(days=1) if changed else None
