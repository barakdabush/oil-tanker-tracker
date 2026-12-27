"""How we ask IMF PortWatch: few requests, patient when it is busy, and never half an answer."""

from datetime import date, datetime, timezone

import httpx
import pytest

from app.services import portwatch_client
from app.services.portwatch_client import MAX_TRIES, STRAITS_TABLE, PortWatchError, fetch_rows, published_at

BUSY = {"error": {"code": 429, "message": "Unable to perform query. Too many requests."}}
STRAITS = ("chokepoint1", "chokepoint6")


def page(*rows, more=False):
    return {"features": [{"attributes": {"row": row}} for row in rows], "exceededTransferLimit": more}


@pytest.fixture
def portwatch(monkeypatch):
    """Gives a client that returns these answers one by one, and the list of requests that it got."""
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(portwatch_client.asyncio, "sleep", sleep)

    def answering(*answers):
        left, asked = iter(answers), []

        def handle(request):
            asked.append(request.url)
            answer = next(left)
            return httpx.Response(answer) if isinstance(answer, int) else httpx.Response(200, json=answer)

        return httpx.AsyncClient(transport=httpx.MockTransport(handle)), asked, waits

    return answering


async def _rows(client):
    found = await fetch_rows(client, STRAITS_TABLE, STRAITS, date(2026, 12, 1), "portid", 2)
    return [attributes["row"] for attributes in found]


async def test_all_places_in_one_question_page_by_page(portwatch):
    client, asked, _ = portwatch(page(1, 2, more=True), page(3))
    assert await _rows(client) == [1, 2, 3]
    assert [url.params["resultOffset"] for url in asked] == ["0", "2"]
    assert asked[0].params["where"] == "portid IN ('chokepoint1','chokepoint6') AND date >= DATE '2026-12-01'"


@pytest.mark.parametrize("busy", [BUSY, 429])
async def test_it_waits_a_minute_when_portwatch_is_busy(portwatch, busy):
    client, asked, waits = portwatch(busy, page(1))
    assert await _rows(client) == [1]
    assert len(asked) == 2 and waits[0] > 60


async def test_a_missing_page_gives_an_error_and_not_half_the_rows(portwatch):
    client, _, _ = portwatch(page(1, 2, more=True), *[BUSY] * MAX_TRIES)
    with pytest.raises(PortWatchError):
        await _rows(client)
    client, asked, _ = portwatch({"error": {"code": 400, "message": "Invalid query"}})
    with pytest.raises(PortWatchError):
        await _rows(client)
    assert len(asked) == 1  # Asking a wrong question again does not help


async def test_when_the_data_last_changed(portwatch):
    client, _, _ = portwatch({"editingInfo": {"dataLastEditDate": 1798000000000}}, {"name": "no date"})
    assert await published_at(client, STRAITS_TABLE) == datetime(2026, 12, 23, 4, 26, 40, tzinfo=timezone.utc)
    assert await published_at(client, STRAITS_TABLE) is None
