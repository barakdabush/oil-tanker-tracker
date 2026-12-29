"""Slow forecast work must not freeze the API, and the same question asked at once is worked out once."""

import asyncio
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api import forecast as forecast_api
from app.config import settings
from app.main import app
from app.services import data_quality_audit, deep_oil_forecaster, heavy_reports, news_predictor, oil_price_predictor
from app.services.heavy_reports import SharedReports, run_heavy

ADMIN = {"X-Debug-Token": "secret-token"}
LONG_ENOUGH = 10  # Seconds. Only a broken version waits this long


@pytest.fixture(autouse=True)
def fresh_reports(monkeypatch):
    """No database, the admin token set, and nothing kept from another test."""

    @asynccontextmanager
    async def no_database():
        yield object()

    monkeypatch.setattr(heavy_reports, "async_session", no_database)
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "secret-token")
    for name in ("bottom_line_reports", "replay_reports", "feature_importance_reports", "diagnostic_reports"):
        monkeypatch.setattr(forecast_api, name, SharedReports(ttl_seconds=600, max_entries=8))


def api_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


async def test_another_request_is_answered_while_a_forecast_report_is_calculated(monkeypatch):
    started, other_request_answered = threading.Event(), threading.Event()

    def slow_calculation(**_):
        started.set()
        # On the event loop nobody could set this, so it would end with False
        return {"answered_meanwhile": other_request_answered.wait(LONG_ENOUGH)}

    monkeypatch.setattr(oil_price_predictor, "_load_5y_daily_rows", AsyncMock(return_value=([], {})))
    monkeypatch.setattr(oil_price_predictor, "compute_oos_feature_importance", slow_calculation)
    async with api_client() as client:
        report = asyncio.create_task(client.get("/api/forecast/feature-importance"))
        await asyncio.to_thread(started.wait, LONG_ENOUGH)
        other = await client.get("/api/forecast/model-benchmark")  # Refused at once: no token
        other_request_answered.set()
        assert other.status_code == 401
        assert (await report).json()["answered_meanwhile"] is True


async def test_same_request_at_the_same_time_is_calculated_once(monkeypatch):
    calls = []

    async def build(db, **options):
        calls.append(options["horizon"])
        await asyncio.sleep(0)
        return {"horizon": options["horizon"]}

    monkeypatch.setattr(forecast_api, "build_feature_importance_report", build)
    async with api_client() as client:
        same = [client.get("/api/forecast/feature-importance?horizon=5d") for _ in range(6)]
        other = client.get("/api/forecast/feature-importance?horizon=3d")
        replies = await asyncio.gather(*same, other)
        assert [r.json()["horizon"] for r in replies] == ["5d"] * 6 + ["3d"]
        await client.get("/api/forecast/feature-importance?horizon=5d")
    assert sorted(calls) == ["3d", "5d"]


async def test_failure_reaches_every_caller_but_is_not_kept():
    reports, calls = SharedReports(ttl_seconds=600, max_entries=8), []

    async def build(_db):
        calls.append(1)
        await asyncio.sleep(0)
        if len(calls) == 1:
            raise RuntimeError("source down")
        return "report"

    first = await asyncio.gather(*(reports.get("key", build) for _ in range(3)), return_exceptions=True)
    assert [str(e) for e in first] == ["source down"] * 3
    assert await reports.get("key", build) == "report"
    assert len(calls) == 2


async def test_unavailable_result_is_asked_again():
    reports, answers = SharedReports(ttl_seconds=600, max_entries=8), [None, "report"]

    async def build(_db):
        return answers.pop(0)

    assert await reports.get("key", build) is None
    assert await reports.get("key", build) == "report"


async def test_first_caller_going_away_does_not_stop_the_others():
    reports, calls = SharedReports(ttl_seconds=600, max_entries=8), []
    started, finish = asyncio.Event(), asyncio.Event()

    async def build(_db):
        calls.append(1)
        started.set()
        await finish.wait()
        return "report"

    first = asyncio.create_task(reports.get("key", build))
    await started.wait()
    second = asyncio.create_task(reports.get("key", build))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    assert await second == "report"
    assert await reports.get("key", build) == "report"
    assert len(calls) == 1


async def test_report_started_before_a_clear_is_not_kept():
    reports, answers = SharedReports(ttl_seconds=600, max_entries=8), ["old model", "new model"]
    started, finish = asyncio.Event(), asyncio.Event()

    async def build(_db):
        started.set()
        await finish.wait()
        return answers.pop(0)

    early = asyncio.create_task(reports.get("key", build))
    await started.wait()
    reports.clear()
    finish.set()
    assert await early == "old model"
    assert await reports.get("key", build) == "new model"


async def test_number_of_kept_reports_is_limited_and_they_expire(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(heavy_reports.time, "monotonic", lambda: now)
    reports, calls = SharedReports(ttl_seconds=60, max_entries=2), []

    async def ask(key):
        async def build(_db):
            calls.append(key)
            return key
        return await reports.get(key, build)

    for key in ("a", "b", "a", "c", "a", "b"):  # c pushes out b, the one not used for the longest time
        await ask(key)
    assert calls == ["a", "b", "c", "b"]
    now += 60
    await ask("b")
    assert calls == ["a", "b", "c", "b", "b"]


async def test_different_reports_are_made_one_at_a_time():
    reports = [SharedReports(ttl_seconds=600, max_entries=8) for _ in range(2)]
    busy, most_busy = 0, 0

    async def build(_db):
        nonlocal busy, most_busy
        busy += 1
        most_busy = max(most_busy, busy)
        await asyncio.sleep(0)
        busy -= 1
        return "report"

    await asyncio.gather(*(report.get(key, build) for report in reports for key in "abc"))
    assert most_busy == 1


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


class EmptyResult:
    def scalars(self):
        return self

    def all(self):
        return []

    def scalar(self):
        return None

    def scalar_one_or_none(self):
        return None


class EmptyDatabase:
    async def execute(self, *_):
        return EmptyResult()


async def test_news_memory_audit_and_models_are_calculated_off_the_event_loop(monkeypatch):
    threads = {}

    def note_thread(module, name, result):
        def calculate(*_, **__):
            threads[name] = threading.current_thread()
            return result
        monkeypatch.setattr(module, name, calculate)

    memory = news_predictor.NewsAnalogMemory([])
    note_thread(news_predictor, "NewsAnalogMemory", memory)
    note_thread(data_quality_audit, "_audit_loaded_tables", {})
    note_thread(data_quality_audit, "_find_spikes", {})
    note_thread(oil_price_predictor, "_compute_ml_risk_signals", {h: ({}, None, {}, None) for h in ("3d", "5d", "7d")})
    note_thread(deep_oil_forecaster, "predict_deep_model_from_bars", None)
    monkeypatch.setattr(memory, "predict_for_events", lambda *_: threads.update(events=threading.current_thread()) or [])

    db = EmptyDatabase()
    await data_quality_audit.run_data_quality_audit(db)
    await data_quality_audit.build_spike_forensics_report(db)
    await oil_price_predictor.build_bottom_line_forecast(db)
    bar = type("Bar", (), dict(symbol="BZ=F", bar_date=datetime.now(timezone.utc).date(), open=1, high=1, low=1, close=1, volume=1))
    monkeypatch.setattr(deep_oil_forecaster, "_load_cached_bundle", AsyncMock(return_value=type("Bundle", (), {"meta": {}})))
    monkeypatch.setattr(EmptyResult, "all", lambda self: [bar])
    await deep_oil_forecaster.get_deep_model_forecast(db, symbol="BZ=F")

    assert set(threads) == {
        "NewsAnalogMemory", "_audit_loaded_tables", "_find_spikes", "_compute_ml_risk_signals", "events",
        "predict_deep_model_from_bars",
    }
    assert threading.current_thread() not in threads.values()


@pytest.mark.parametrize("path", ["model-benchmark", "data-quality", "spike-forensics"])
async def test_diagnostic_reports_need_the_admin_token(monkeypatch, path):
    build = AsyncMock(return_value={"report": path})
    monkeypatch.setattr(forecast_api, "build_model_benchmark_report", build)
    monkeypatch.setattr(data_quality_audit, "run_data_quality_audit", build)
    monkeypatch.setattr(data_quality_audit, "build_spike_forensics_report", build)
    async with api_client() as client:
        assert (await client.get(f"/api/forecast/{path}")).status_code == 401
        build.assert_not_awaited()
        assert (await client.get(f"/api/forecast/{path}", headers=ADMIN)).json() == {"report": path}


@pytest.mark.parametrize("path", ["bottom-line", "replay", "feature-importance", "spike-outlook"])
def test_reports_on_a_page_stay_public(path):
    route = next(r for r in app.routes if r.path == f"/api/forecast/{path}")
    assert forecast_api.require_debug_token not in [d.call for d in route.dependant.dependencies]
