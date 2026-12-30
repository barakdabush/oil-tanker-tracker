"""Slow calculations must not freeze the API."""

import asyncio
import threading
from unittest.mock import AsyncMock

import httpx

from app.config import settings
from app.database import get_db
from app.main import app
from app.services import data_quality_audit, news_analog_memory
from app.services.heavy_reports import run_heavy

LONG_ENOUGH = 10  # Seconds. Only a broken version waits this long


async def test_other_work_goes_on_during_a_slow_calculation():
    started, other_work_done = threading.Event(), threading.Event()

    def slow_calculation():
        started.set()
        # On the event loop nobody could set this, so it would end with False
        return other_work_done.wait(LONG_ENOUGH)

    calculation = asyncio.create_task(run_heavy(slow_calculation))
    await asyncio.to_thread(started.wait, LONG_ENOUGH)
    other_work_done.set()
    assert await calculation is True


async def test_heavy_work_of_a_caller_that_gave_up_still_blocks_the_next():
    """The thread cannot be stopped, so the next piece must wait for it."""
    started, finish = threading.Event(), threading.Event()
    order = []

    def first():
        started.set()
        finish.wait(LONG_ENOUGH)
        order.append("first")

    abandoned = asyncio.create_task(run_heavy(first))
    await asyncio.to_thread(started.wait, LONG_ENOUGH)
    abandoned.cancel()
    following = asyncio.create_task(run_heavy(order.append, "second"))
    await asyncio.sleep(0)
    finish.set()
    await following
    assert order == ["first", "second"]


class EmptyDatabase:
    """Answers every query with no rows."""

    async def execute(self, *_):
        return self

    def scalars(self):
        return self

    def all(self):
        return []


async def test_news_memory_and_data_audit_are_calculated_off_the_event_loop(monkeypatch):
    threads = {}

    def note_thread(module, name):
        monkeypatch.setattr(module, name, lambda *_, **__: threads.update({name: threading.current_thread()}))

    note_thread(news_analog_memory, "NewsAnalogMemory")
    note_thread(data_quality_audit, "_audit_loaded_tables")
    await news_analog_memory.build_news_analog_memory(EmptyDatabase())
    await data_quality_audit.run_data_quality_audit(EmptyDatabase())

    assert set(threads) == {"NewsAnalogMemory", "_audit_loaded_tables"}
    assert threading.current_thread() not in threads.values()


async def test_data_audit_needs_the_admin_token(monkeypatch):
    audit = AsyncMock(return_value={"findings": []})
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "secret-token")
    monkeypatch.setattr(data_quality_audit, "run_data_quality_audit", audit)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        assert (await client.get("/api/forecast/data-quality")).status_code == 401
        audit.assert_not_awaited()
        reply = await client.get("/api/forecast/data-quality", headers={"X-Debug-Token": "secret-token"})
    assert reply.json() == {"findings": []}
