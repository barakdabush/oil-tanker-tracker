"""How complete our data is."""

import time
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.data_quality import CargoCoverageResponse
from app.services.cargo_coverage import load_cargo_coverage

router = APIRouter()

_CACHE_SECONDS = 10 * 60  # Reads the whole fleet, and it changes slowly
_cached: Optional[tuple[float, CargoCoverageResponse]] = None


@router.get("/cargo", response_model=CargoCoverageResponse)
async def get_cargo_coverage(db: AsyncSession = Depends(get_db)):
    global _cached
    if _cached is None or time.monotonic() - _cached[0] > _CACHE_SECONDS:
        _cached = (time.monotonic(), await load_cargo_coverage(db))
    return _cached[1]
