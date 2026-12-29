"""What we show as history after a headline is the plain record of similar past events, not the model's estimate."""

import math
import statistics
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import news
from app.database import get_db
from app.services.news_predictor import HistoricalEventRecord, NewsAnalogMemory
from app.services.similar_event_history import MIN_SIMILAR_EVENT_DAYS, summarize_similar_event_moves

EVENT_TIME = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
# One extreme move, which the model cuts off and the history must keep
MOVES_PCT = [-2.1, 0.4, 0.9, 1.5, 3.4, 37.0]


def _record(event_id: int, at: datetime, returns: dict[str, float]) -> HistoricalEventRecord:
    return HistoricalEventRecord(
        id=event_id,
        headline="Tanker struck by drone in Strait of Hormuz",
        summary="",
        event_type="chokepoint_attack_blockade",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=at,
        market_aligned_at=at,
        effective_direction=0.85,
        effective_severity=0.9,
        prior_rank_score=50.0,
        returns=returns,
        vol_20d=0.02,
        price_t0=80.0,
    )


def _past_events(moves_pct: list[float], horizon: str = "3d") -> list[HistoricalEventRecord]:
    return [
        _record(i + 1, EVENT_TIME - timedelta(days=30 * (i + 1)), {horizon: math.log(1 + move / 100)})
        for i, move in enumerate(moves_pct)
    ]


@pytest.fixture
def get_prediction(monkeypatch):
    """Ask the endpoint for event 999, with these past events in memory."""

    def _get(past_events: list[HistoricalEventRecord]) -> dict:
        memory = NewsAnalogMemory(records=[*past_events, _record(999, EVENT_TIME, {})])

        async def _fake_memory(*_args, **_kwargs):
            return memory

        monkeypatch.setattr(news, "build_news_analog_memory", _fake_memory)
        app = FastAPI()
        app.include_router(news.router, prefix="/api/news")
        app.dependency_overrides[get_db] = lambda: None
        response = TestClient(app).get("/api/news/events/999/prediction")
        assert response.status_code == 200
        return response.json()

    return _get


def test_median_and_range_are_the_raw_moves_of_the_past_events(get_prediction):
    window = get_prediction(_past_events(MOVES_PCT))["horizons"]["3d"]

    assert window["history"]["event_count"] == len(MOVES_PCT)
    assert window["history"]["median_pct"] == pytest.approx(statistics.median(MOVES_PCT), abs=0.01)
    assert window["history"]["lowest_pct"] == pytest.approx(-2.1, abs=0.01)
    assert window["history"]["highest_pct"] == pytest.approx(37.0, abs=0.01)
    # The model's own figure is weighted, cut off and shrunk, so it is not the median
    assert abs(window["expected_return_pct"] - window["history"]["median_pct"]) > 0.3


@pytest.mark.parametrize("event_count", [0, 1, MIN_SIMILAR_EVENT_DAYS - 1])
def test_too_few_events_give_no_figure_and_not_zero(get_prediction, event_count):
    history = get_prediction(_past_events(MOVES_PCT[:event_count]))["horizons"]["3d"]["history"]

    assert history["event_count"] == event_count
    assert history["median_pct"] is None
    assert history["lowest_pct"] is None
    assert history["highest_pct"] is None


def test_an_event_without_a_known_price_move_is_left_out(get_prediction):
    without_3d_price = _record(50, EVENT_TIME - timedelta(days=15), {"24h": 0.01})
    windows = get_prediction([*_past_events(MOVES_PCT), without_3d_price])["horizons"]

    assert windows["3d"]["history"]["event_count"] == len(MOVES_PCT)
    assert windows["3d"]["history"]["median_pct"] == pytest.approx(statistics.median(MOVES_PCT), abs=0.01)
    assert windows["7d"]["history"]["event_count"] == 0
    assert windows["7d"]["history"]["median_pct"] is None


def test_many_headlines_of_one_day_are_not_enough():
    one_day = [(EVENT_TIME + timedelta(minutes=i), 0.05) for i in range(10)]
    history = summarize_similar_event_moves(one_day)

    assert (history.event_count, history.event_day_count) == (10, 1)
    assert history.median_pct is None


def test_events_after_or_just_before_the_headline_are_not_history(get_prediction):
    too_late = [
        _record(100 + i, EVENT_TIME + timedelta(days=offset), {"3d": 0.5}) for i, offset in enumerate([-6, -1, 1, 20])
    ]
    history = get_prediction([*_past_events(MOVES_PCT), *too_late])["horizons"]["3d"]["history"]

    assert history["event_count"] == len(MOVES_PCT)
    assert history["highest_pct"] == pytest.approx(37.0, abs=0.01)
