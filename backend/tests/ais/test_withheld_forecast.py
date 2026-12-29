"""A price forecast that has not passed validation reaches no customer, and no time is spent on it."""

import importlib.util
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api import agent_intel
from app.database import get_db
from app.main import app
from app.schemas import FleetStatus
from app.schemas.agent_intel import AgentIntelContextResponse
from app.schemas.forecast import DeepModelForecast, ModelGate
from app.services import forecast_reports, heavy_reports, ml_model_trainer, oil_price_predictor
from app.services.heavy_reports import SharedReports
from app.services.news_predictor import HistoricalEventRecord, NewsAnalogMemory

AGENTS = Path(__file__).resolve().parents[3] / ".github" / "agents"
NOW = datetime.now(timezone.utc)
HEADLINE = "Tanker attacked in the Strait of Hormuz, blockade feared"


def news_event(number: int, age: timedelta, returns: dict) -> HistoricalEventRecord:
    return HistoricalEventRecord(
        id=number, headline=HEADLINE, summary="", event_type="chokepoint_attack_blockade", chokepoints=("Hormuz",),
        entities=(), first_seen_at=NOW - age, market_aligned_at=NOW - age, effective_direction=0.9,
        effective_severity=0.9, prior_rank_score=50.0, returns=returns, vol_20d=0.02,
    )


class NoRows:
    def scalars(self):
        return self

    def all(self):
        return []

    def first(self):
        return None

    def scalar(self):
        return None

    def scalar_one_or_none(self):
        return None


class EmptyDatabase:
    async def execute(self, *_, **__):
        return NoRows()

    async def commit(self):
        pass


@pytest.fixture
def world(monkeypatch):
    """One fresh headline whose past look-alikes all moved the price up. The gates start closed."""

    @asynccontextmanager
    async def empty_database():
        yield EmptyDatabase()

    rise = {"4h": 0.02, "24h": 0.04, "3d": 0.05, "7d": 0.06}
    memory = NewsAnalogMemory(
        [news_event(0, timedelta(hours=2), {})]
        + [news_event(n, timedelta(days=30 * n), rise) for n in range(1, 9)]
    )
    gates = {"four_pillar": False, "deep_ensemble": False}
    monkeypatch.setattr(forecast_reports, "gate_all", lambda _symbol: {
        model: ModelGate(status="passed" if show else "failed", show=show, reasons=[] if show else ["Skill too low"])
        for model, show in gates.items()
    })
    monkeypatch.setattr(heavy_reports, "async_session", empty_database)
    monkeypatch.setattr(oil_price_predictor, "build_news_analog_memory", AsyncMock(return_value=memory))
    monkeypatch.setattr(ml_model_trainer, "load_latest_artifacts", AsyncMock(return_value={}))
    risk = {h: ({}, None, {}, None) for h in ("3d", "5d", "7d")}
    calls = {"risk_models": 0, "deep_model": 0}

    def risk_models(*_):
        calls["risk_models"] += 1
        return risk

    async def deep_model(_db, symbol, spot_override):
        calls["deep_model"] += 1
        return DeepModelForecast(
            symbol=symbol, as_of_date=NOW.date(), current_price_usd=80, daily_vol_pct=2, n_models=1, horizons={}
        )

    monkeypatch.setattr(oil_price_predictor, "_compute_ml_risk_signals", risk_models)
    monkeypatch.setattr(forecast_reports, "get_deep_model_forecast", deep_model)
    for name in ("bottom_line_reports", "deep_model_reports"):
        monkeypatch.setattr(forecast_reports, name, SharedReports(ttl_seconds=600, max_entries=4))

    # The other parts of the analyst's context are not under test
    monkeypatch.setattr(agent_intel, "load_fleet_status", AsyncMock(return_value=FleetStatus(
        total_vessels=1, in_transit=1, at_port=0, waiting=0, stopped_at_sea=0, state_unknown=0, currently_dark=0,
        silent_unclear=0, out_of_range=0, silent_not_judged=0, loaded=1, ballast=0)))
    monkeypatch.setattr(agent_intel, "count_ongoing_meetings", AsyncMock(return_value=0))
    monkeypatch.setattr(agent_intel, "load_cargo_moved", AsyncMock(return_value=(0, 0.0)))
    monkeypatch.setattr(agent_intel, "load_counted_days", AsyncMock(return_value={}))
    monkeypatch.setattr(agent_intel, "_build_impact_matrix", AsyncMock(return_value=type("Matrix", (), {"rows": []})))
    app.dependency_overrides[get_db] = lambda: EmptyDatabase()
    yield type("World", (), dict(gates=gates, calls=calls, client=TestClient(app)))
    app.dependency_overrides.pop(get_db)


def bottom_line(world) -> dict:
    reply = world.client.get("/api/forecast/bottom-line")
    assert reply.status_code == 200
    return reply.json()


def agent_forecast(world) -> dict:
    reply = world.client.get("/api/agent-intel/context")
    assert reply.status_code == 200
    return AgentIntelContextResponse.model_validate(reply.json()).forecast_ml


def test_a_validated_forecast_says_what_the_news_is_expected_to_do(world):
    """The wording that the next tests look for does exist when the gate is open."""
    world.gates.update(four_pillar=True)
    shown = bottom_line(world)
    assert shown["top_drivers"][0]["expected_move_pct"] > 0
    assert "is projected" in shown["top_drivers"][0]["detail"] and "implying" in shown["pillars"][0]["summary"]
    assert set(shown["horizons"]) == {"3d", "5d", "7d"} and shown["composite_score"] > 0
    assert set(agent_forecast(world)["horizons"]) == {"3d", "5d", "7d"}


def test_withheld_forecast_keeps_the_headline_and_counts_but_no_expected_move(world):
    withheld = bottom_line(world)
    assert withheld["forecast_withheld"] and withheld["horizons"] == {} and withheld["composite_score"] is None
    driver, pillar = withheld["top_drivers"][0], withheld["pillars"][0]
    assert driver["title"] == HEADLINE
    assert [driver[k] for k in ("expected_move_pct", "horizon", "confidence_pct")] == [None] * 3
    assert driver["impact_direction"] == "withheld"
    assert pillar["key"] == "news_analogs" and pillar["score"] is None and pillar["direction"] == "withheld"
    assert pillar["metrics"] == ["1 news events in the last 48 hours, 9 events in the history"]
    text = json.dumps([withheld["top_drivers"], withheld["pillars"][0]])
    assert "%" not in text and "projected" not in text and "implying" not in text


def test_ai_analyst_gets_no_price_forecast_when_it_is_withheld(world):
    context = agent_forecast(world)
    assert set(context) == {
        "symbol", "current_price_usd", "forecast_withheld", "withheld_reason", "observations"
    }
    assert context["forecast_withheld"] is True and "Skill too low" in context["withheld_reason"]
    news = context["observations"]["News Analog Memory"]
    assert news == ["1 news events in the last 48 hours, 9 events in the history"]


def test_withheld_models_are_not_run(world):
    bottom_line(world)
    agent_forecast(world)
    assert world.calls == {"risk_models": 0, "deep_model": 0}

    world.gates.update(deep_ensemble=True)
    shown = bottom_line(world)
    assert shown["deep_model"] is not None and shown["horizons"] == {}
    assert world.calls == {"risk_models": 0, "deep_model": 1}


def test_opening_or_closing_the_gate_is_seen_at_once(world):
    assert bottom_line(world)["horizons"] == {}
    world.gates.update(four_pillar=True)
    assert set(bottom_line(world)["horizons"]) == {"3d", "5d", "7d"}
    world.gates.update(four_pillar=False)
    assert bottom_line(world)["top_drivers"][0]["expected_move_pct"] is None
    world.gates.update(four_pillar=True)  # The kept forecast was not changed by withholding it
    assert bottom_line(world)["top_drivers"][0]["expected_move_pct"] > 0


@pytest.fixture
def briefing_script():
    spec = importlib.util.spec_from_file_location("run_market_briefing", AGENTS / "run_market_briefing.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


@pytest.mark.parametrize("forecast, told", [
    ({"forecast_withheld": True}, True),
    ({}, True),
    ({"forecast_withheld": False, "horizons": {"5d": {}}}, False),
])
def test_analyst_is_told_about_a_withheld_forecast_before_the_long_json(monkeypatch, briefing_script, forecast, told):
    sent = {}

    def reply(_url, payload=None, **_):
        sent.update(payload)
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(briefing_script, "http_json", reply)
    context = {"news_intel": "x" * 40_000, "forecast_ml": forecast}
    briefing_script.call_llm_analyst("rules", context, ("url", "key", "model"))
    assert sent["messages"][1]["content"].startswith("NO VALIDATED PRICE FORECAST") is told
    assert "### When the forecast is withheld" in (AGENTS / "market_analyst.md").read_text()
