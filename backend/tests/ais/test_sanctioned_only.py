"""The map's "Sanctioned only" filter, through the vessels endpoint."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api import vessels


@pytest.mark.asyncio
async def test_only_sure_matches_are_listed_and_filtered_before_the_limit(monkeypatch):
    sure, possible, clean = 111, 222, 333
    matches = {sure: SimpleNamespace(certain=True), possible: SimpleNamespace(certain=False)}
    candidates, counted, page = MagicMock(), MagicMock(), MagicMock()
    candidates.all.return_value = [SimpleNamespace(mmsi=mmsi) for mmsi in (sure, possible, clean)]
    counted.scalar.return_value = 1
    page.scalars.return_value.all.return_value = []
    db = AsyncMock()
    db.execute.side_effect = [candidates, counted, page]
    monkeypatch.setattr(vessels, "find_sanctions", AsyncMock(return_value=matches))
    monkeypatch.setattr(vessels, "serialize_vessels", AsyncMock(return_value=[]))

    await vessels.list_vessels(
        limit=1, offset=0, search=None, status=None, schedule_status=None, seen_within_hours=48,
        sanctioned_only=True, lat_min=None, lon_min=None, lat_max=None, lon_max=None, db=db,
    )

    page_query = db.execute.call_args_list[-1].args[0].compile(compile_kwargs={"literal_binds": True})
    assert f"vessels.mmsi IN ({sure})" in str(page_query)
