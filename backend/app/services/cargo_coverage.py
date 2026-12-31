"""For how many tankers we know the cargo capacity and the cargo on board, by size."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vessel
from app.schemas.data_quality import CargoCoverage, CargoCoverageResponse
from app.services.ship_records import is_latest_record
from app.services.vessel_cargo import cargo_weight, is_gas_carrier
from app.utils.cargo import DWT_SOURCE_GROSS_TONNAGE, DWT_SOURCE_SISTERS, sourced_dwt
from app.utils.port_zones import commercial_tanker_filter
from app.utils.tanker_types import size_class

WINDOW_DAYS = 7
_SIZES = ("VLCC", "Suezmax", "Aframax", "Panamax", "MR", "Handy", "Small", None)
_ESTIMATED_CAPACITY = (DWT_SOURCE_GROSS_TONNAGE, DWT_SOURCE_SISTERS)
_COLUMNS = (
    "name", "length", "beam", "draft", "max_draft", "dwt", "dwt_source", "is_gas_carrier", "cargo_status",
    "own_empty_draft", "own_full_draft",
)


def _capacity_field(ship) -> str:
    if not sourced_dwt(ship.dwt, ship.dwt_source):
        return "capacity_unknown"
    return "capacity_estimated" if ship.dwt_source in _ESTIMATED_CAPACITY else "capacity_sourced"


def _cargo_field(ship) -> str:
    if cargo_weight(ship) is not None:
        return "cargo_estimated"
    return "cargo_gas" if is_gas_carrier(ship) else "cargo_unknown"


def summarize(ships: Iterable) -> tuple[CargoCoverage, list[CargoCoverage]]:
    """``(all ships, one row per size that has ships)``."""
    total = CargoCoverage()
    rows = {size: CargoCoverage(size_class=size) for size in _SIZES}
    for ship in ships:
        size = size_class(ship.dwt, ship.dwt_source, ship.length, ship.beam)
        fields = ("ships", _capacity_field(ship), _cargo_field(ship))
        for row in (total, rows[size]):
            for field in fields:
                setattr(row, field, getattr(row, field) + 1)
    return total, [row for row in rows.values() if row.ships]


async def load_cargo_coverage(db: AsyncSession) -> CargoCoverageResponse:
    """Each shown tanker heard in the last week, counted once."""
    now = datetime.now(timezone.utc)
    ships = await db.execute(
        select(*(getattr(Vessel, column) for column in _COLUMNS)).where(
            Vessel.last_seen >= now - timedelta(days=WINDOW_DAYS),
            commercial_tanker_filter(Vessel),
            is_latest_record(Vessel),
        )
    )
    total, sizes = summarize(ships.all())
    return CargoCoverageResponse(checked_at=now, window_days=WINDOW_DAYS, total=total, sizes=sizes)
