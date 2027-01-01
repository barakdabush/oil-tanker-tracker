"""How many new Copernicus images the map may still ask for (docs/satellite-compare.md).

The count is in the database, so that a restart does not start it again.
"""

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.database import async_session
from app.models import SatelliteImageDay

MAX_NEW_IMAGES_PER_DAY = 40
MAX_NEW_IMAGES_PER_MONTH = 1000


class ImageLimitReached(Exception):
    """No more new images for now, so that the ship detector keeps its share of the Copernicus quota."""


async def count_new_image(today: Optional[date] = None) -> None:
    """Count one new image, or raise ImageLimitReached without counting it. Days and months are in UTC."""
    day = today or datetime.now(timezone.utc).date()
    count_one = (
        insert(SatelliteImageDay)
        .values(day=day, new_images=1)
        .on_conflict_do_update(
            index_elements=[SatelliteImageDay.day],
            set_={"new_images": SatelliteImageDay.new_images + 1},
            where=SatelliteImageDay.new_images < MAX_NEW_IMAGES_PER_DAY,
        )
        .returning(SatelliteImageDay.new_images)
    )
    this_month = select(func.sum(SatelliteImageDay.new_images)).where(
        SatelliteImageDay.day.between(day.replace(day=1), day)
    )
    # An exception rolls the count back. The row of today stays locked until then, so two requests cannot both be the last
    async with async_session() as session, session.begin():
        if (await session.execute(count_one)).scalar() is None:
            raise ImageLimitReached("No more new satellite images today (UTC).")
        if (await session.execute(this_month)).scalar_one() > MAX_NEW_IMAGES_PER_MONTH:
            raise ImageLimitReached("No more new satellite images this month.")
