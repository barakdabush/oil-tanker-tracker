"""Past identities from Global Fishing Watch, shaped like its answer for TASSOS (IMO 9408695)."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.config import settings
from app.services import gfw_identity_fetcher as gfw

IMO = 9408695


def _seen(mmsi, name, start, end, imo=str(IMO), messages=5000):
    return {
        "ssvid": str(mmsi), "shipname": name, "imo": imo, "messagesCounter": messages,
        "transmissionDateFrom": f"{start}T00:00:00Z", "transmissionDateTo": f"{end}T00:00:00Z",
    }


PAYLOAD = {"entries": [
    {
        "registryInfo": [_seen(636022764, "TASSOS", "2024-10-09", "2025-09-15", messages=None)],
        "selfReportedInfo": [_seen(636022764, "BAY GLOBAL", "2023-02-17", "2025-10-14")],
    },
    {"registryInfo": [], "selfReportedInfo": [
        _seen(613442805, "TASSOS", "2026-05-18", "2026-11-10"),
        _seen(577706100, "TASSOS", "2026-05-18", "2026-05-19", messages=3),
        _seen(538011343, "CRYSTAL", "2024-10-21", "2026-03-27", imo="9223887"),
    ]},
]}


def test_every_name_of_this_imo_is_kept_and_noise_is_not():
    rows = gfw.parse_identities(PAYLOAD, IMO)
    assert [(r["mmsi"], r["name"]) for r in rows] == [(613442805, "TASSOS"), (636022764, "BAY GLOBAL"), (636022764, "TASSOS")]
    assert {(r["imo"], r["source"]) for r in rows} == {(IMO, "gfw")}


def test_placeholder_imo_is_ignored():
    many = [_seen(200_000_000 + i, "SHIP", "2025-01-01", "2026-01-01") for i in range(21)]
    assert gfw.parse_identities({"entries": [{"selfReportedInfo": many}]}, IMO) == []


@pytest.mark.asyncio
async def test_each_ship_is_looked_up_once_a_day_and_a_refusal_stops(monkeypatch):
    session = MagicMock(commit=AsyncMock())
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    saved = AsyncMock()
    monkeypatch.setattr(gfw, "async_session", lambda: session)
    monkeypatch.setattr(gfw, "_sts_imos", AsyncMock(return_value=[IMO, 9223887]))
    monkeypatch.setattr(gfw, "save_identities", saved)
    monkeypatch.setattr(gfw.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(settings, "GFW_API_TOKEN", "token")
    request = httpx.Request("GET", "http://gfw")
    replies = [httpx.Response(200, json=PAYLOAD, request=request), httpx.Response(429, request=request), httpx.Response(200, json={}, request=request)]
    monkeypatch.setattr(gfw.httpx.AsyncClient, "get", AsyncMock(side_effect=replies))

    fetcher = gfw.GfwIdentityFetcher()
    assert [await fetcher.fetch_and_store() for _ in range(3)] == [1, 1, 0]
    assert len(saved.await_args_list[0].args[1]) == 3
