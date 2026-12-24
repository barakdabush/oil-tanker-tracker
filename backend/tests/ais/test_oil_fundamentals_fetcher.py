"""The routine EIA run asks for 90 days, which is only about 13 weekly rows."""

from datetime import date, timedelta

import httpx
import pytest

from app.config import settings
from app.services.oil_fundamentals_fetcher import EIA_PUBLIC_HTML_URL, OilFundamentalsFetcher

START = date(2026, 9, 25)


async def _fetch(monkeypatch, weeks: int) -> tuple[dict[date, float], list[str]]:
    monkeypatch.setattr(settings, "EIA_API_KEY", "test-key")
    rows = [{"period": (START + timedelta(weeks=i)).isoformat(), "value": str(400_000 + i)} for i in range(weeks)]
    hosts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if str(request.url).startswith(EIA_PUBLIC_HTML_URL):
            return httpx.Response(200, text="")
        return httpx.Response(200, json={"response": {"data": rows}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        return await OilFundamentalsFetcher()._fetch_eia_series(client, "WCESTUS1", START), hosts


@pytest.mark.asyncio
async def test_keeps_the_13_weeks_of_a_routine_run(monkeypatch):
    values, hosts = await _fetch(monkeypatch, weeks=13)
    assert len(values) == 13
    assert values[START] == 400_000
    assert hosts == ["api.eia.gov"]


@pytest.mark.asyncio
async def test_empty_answer_falls_back_to_the_public_page(monkeypatch):
    values, hosts = await _fetch(monkeypatch, weeks=0)
    assert values == {}
    assert hosts == ["api.eia.gov", "www.eia.gov"]
