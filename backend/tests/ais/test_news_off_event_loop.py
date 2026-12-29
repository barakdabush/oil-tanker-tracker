"""Comparing news with thousands of past events must not freeze the API. The Dashboard asks for it on every visit."""

import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.api import news
from app.database import get_db
from app.schemas.news import NewsEventResponse
from app.services.news_predictor import HistoricalEventRecord, NewsAnalogMemory

NOW = datetime.now(timezone.utc)


def _record(event_id: int) -> HistoricalEventRecord:
    at = NOW - timedelta(days=event_id)
    return HistoricalEventRecord(
        id=event_id, headline=f"Tanker struck near Hormuz {event_id}", summary="", event_type="chokepoint_attack_blockade",
        chokepoints=(), entities=(), first_seen_at=at, market_aligned_at=at, effective_direction=0.5,
        effective_severity=0.5, prior_rank_score=50.0,
    )


@pytest.fixture
def slow_calls(monkeypatch):
    """The thread of every slow calculation, by the news event or the method it was for."""
    memory, threads = NewsAnalogMemory(records=[_record(1), _record(2)]), {}
    real_predict = memory.predict_for_event

    def predict(record, **kwargs):
        threads[record.id] = threading.current_thread()
        return real_predict(record, **kwargs)

    async def load_memory(*_args, **_kwargs):
        return memory

    async def hydrate(*_args, **_kwargs):
        # 3 is newer than the memory, so nothing is known about it
        return [
            NewsEventResponse.model_construct(id=n, prediction=None, headline=f"Event {n}") for n in (2, 3, 1)
        ]

    monkeypatch.setattr(memory, "predict_for_event", predict)
    monkeypatch.setattr(
        memory, "evaluate_walkforward_accuracy",
        lambda **_: threads.update(backtest=threading.current_thread()) or {},
    )
    monkeypatch.setattr(news, "build_news_analog_memory", load_memory)
    monkeypatch.setattr(news, "_hydrate_events", hydrate)
    return threads


class _NoRows:
    async def execute(self, *_):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=list))


async def test_every_headline_gets_its_own_history_off_the_event_loop(slow_calls):
    events = await news.list_news_events(
        days=14, event_type=None, chokepoint=None, min_rank=0.0, sort_by="rank", symbol="BZ=F",
        include_predictions=True, limit=50, db=_NoRows(),
    )

    anchors = [event.prediction and event.prediction.anchored_at for event in events]
    assert anchors == [NOW - timedelta(days=2), None, NOW - timedelta(days=1)]
    assert set(slow_calls) == {1, 2}
    assert threading.current_thread() not in slow_calls.values()


@pytest.mark.parametrize("path, call", [("events/1/prediction", 1), ("backtest", "backtest")])
async def test_other_slow_news_requests_run_off_the_event_loop(slow_calls, path, call):
    app = FastAPI()
    app.include_router(news.router, prefix="/api/news")
    app.dependency_overrides[get_db] = lambda: None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/api/news/{path}")

    assert response.status_code == 200
    assert slow_calls[call] is not threading.current_thread()
