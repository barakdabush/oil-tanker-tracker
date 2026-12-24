"""Global Fishing Watch detections cover every kind of ship; the app is about tankers."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.api import satellite
from app.config import settings
from app.database import get_db
from app.services import gfw_sar_fetcher


@pytest.mark.asyncio
async def test_fishing_boats_are_not_requested(monkeypatch):
    post = AsyncMock(return_value=httpx.Response(200, json={"entries": []}, request=httpx.Request("POST", "http://gfw")))
    monkeypatch.setattr(gfw_sar_fetcher.httpx.AsyncClient, "post", post)
    monkeypatch.setattr(gfw_sar_fetcher.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(settings, "GFW_API_TOKEN", "token")
    await gfw_sar_fetcher.GfwSarFetcher().fetch_and_store()
    filters = {call.kwargs["params"]["filters[0]"] for call in post.await_args_list}
    assert filters == {f"matched='{matched}' and neural_vessel_type='Likely non-fishing'" for matched in ("true", "false")}


@pytest.mark.asyncio
@pytest.mark.parametrize("query, source", [("", "copernicus_s1"), ("?scene_id=S1", "copernicus_s1"), ("?source=gfw_sar", "gfw_sar")])
async def test_detections_are_our_own_unless_asked(query, source):
    result = MagicMock()
    result.scalar.return_value = 0
    result.scalars.return_value.all.return_value = []
    session = MagicMock(execute=AsyncMock(return_value=result))
    app = FastAPI()
    app.include_router(satellite.router)
    app.dependency_overrides[get_db] = lambda: session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(f"/detections{query}")).status_code == 200
    assert all(source in call.args[0].compile().params.values() for call in session.execute.await_args_list)
