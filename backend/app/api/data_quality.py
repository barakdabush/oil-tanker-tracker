"""How complete our data is."""

import time
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.data_quality import CargoCoverageResponse, CrudeExportCheck
from app.services.cargo_coverage import load_cargo_coverage
from app.services.us_crude_exports import load_crude_export_check, load_official_exports

router = APIRouter()

_CACHE_SECONDS = 10 * 60  # Reads the whole fleet, and it changes slowly
_cached: Optional[tuple[float, CargoCoverageResponse]] = None


@router.get("/cargo", response_model=CargoCoverageResponse)
async def get_cargo_coverage(db: AsyncSession = Depends(get_db)):
    global _cached
    if _cached is None or time.monotonic() - _cached[0] > _CACHE_SECONDS:
        _cached = (time.monotonic(), await load_cargo_coverage(db))
    return _cached[1]


@router.get("/us-crude-exports", response_model=CrudeExportCheck)
async def get_us_crude_export_check(db: AsyncSession = Depends(get_db)):
    """Crude we saw loaded for export at US ports, next to the official figure of the EIA."""
    return await load_crude_export_check(db, await load_official_exports(db))
