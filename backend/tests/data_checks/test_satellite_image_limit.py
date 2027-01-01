"""The limit of new satellite images, on a real database."""

import asyncio
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services import satellite_image_limit as limit


@pytest.fixture
def images(db, monkeypatch):
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    monkeypatch.setattr(limit, "async_session", lambda: AsyncSession(engine))
    return db


async def _ask(times, day):
    """How many of these requests at the same moment were allowed."""
    answers = await asyncio.gather(*(limit.count_new_image(day) for _ in range(times)), return_exceptions=True)
    assert all(answer is None or isinstance(answer, limit.ImageLimitReached) for answer in answers)
    return answers.count(None)


@pytest.mark.asyncio
async def test_requests_at_once_stay_within_the_day(images):
    assert await _ask(limit.MAX_NEW_IMAGES_PER_DAY + 10, date(2027, 1, 5)) == limit.MAX_NEW_IMAGES_PER_DAY
    assert await _ask(1, date(2027, 1, 6)) == 1


@pytest.mark.asyncio
async def test_a_full_month_stops_until_the_next_month(images):
    images.execute("INSERT INTO satellite_image_days VALUES ('2027-02-01', %s)", [limit.MAX_NEW_IMAGES_PER_MONTH - 2])
    assert await _ask(5, date(2027, 2, 20)) == 2
    assert await _ask(1, date(2027, 2, 21)) == 0
    images.execute("SELECT sum(new_images) FROM satellite_image_days")
    assert images.fetchone()[0] == limit.MAX_NEW_IMAGES_PER_MONTH  # a refused image is not counted
    assert await _ask(1, date(2027, 3, 1)) == 1
