"""Price forecasts that did not beat a simple guess are gone: from the API, the news and the AI briefing."""

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app.api import agent_intel, news
from app.database import get_db
from app.main import app
from app.schemas import FleetStatus
from app.schemas.agent_intel import BRIEFING_CONTEXT_VERSION
from app.schemas.news import NewsEventResponse
from app.services.news_analog_memory import HistoricalEventRecord, NewsAnalogMemory
from app.services.news_pressure import measure_news_pressure

AGENTS = Path(__file__).resolve().parents[3] / ".github" / "agents"
NOW = datetime.now(timezone.utc)
# Parts of a field name that only a price forecast of ours needs
FORECAST_WORDS = ("predict", "forecast", "expected", "confidence", "verdict", "bias", "target_price", "conviction")


def field_names(value) -> set[str]:
    if isinstance(value, dict):
        return set(value).union(*(field_names(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(field_names(v) for v in value))
    return set()


def forecast_fields(reply: dict) -> set[str]:
    return {name for name in field_names(reply) if any(word in name for word in FORECAST_WORDS)}


class NoRows:
    """A database that answers every query with no rows, and remembers the queries."""

    def __init__(self):
        self.queries = []

    async def execute(self, query, *_, **__):
        self.queries.append(query)
        return self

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


@pytest.fixture
def database():
    empty = NoRows()
    app.dependency_overrides[get_db] = lambda: empty
    yield empty
    app.dependency_overrides.pop(get_db)


@pytest.mark.parametrize("path", [
    "/api/forecast/bottom-line", "/api/forecast/replay", "/api/forecast/feature-importance",
    "/api/forecast/model-benchmark", "/api/forecast/spike-forensics", "/api/forecast/deep-scorecard",
    "/api/news/backtest", "/api/news/events/1/prediction",
])
def test_removed_forecasts_have_no_address(database, path):
    assert TestClient(app).get(path).status_code == 404


@pytest.mark.parametrize("path", ["/api/forecast/retrain", "/api/forecast/upload-deep-model"])
def test_forecast_models_can_not_be_made_or_uploaded(path):
    assert TestClient(app).post(path).status_code == 404


def test_news_shows_what_happened_after_similar_events_and_no_expected_move(monkeypatch, database):
    def event(number: int, age: timedelta, returns: dict) -> HistoricalEventRecord:
        return HistoricalEventRecord(
            id=number, headline="Tanker attacked in the Strait of Hormuz", summary="", event_type="chokepoint_attack_blockade",
            chokepoints=("Hormuz",), entities=(), first_seen_at=NOW - age, market_aligned_at=NOW - age,
            effective_direction=0.9, returns=returns,
        )

    rise = {"4h": 0.02, "24h": 0.04, "3d": 0.05, "7d": 0.06}
    memory = NewsAnalogMemory(
        [event(0, timedelta(hours=2), {}), *(event(n, timedelta(days=30 * n), rise) for n in range(1, 9))]
    )
    shown = NewsEventResponse.model_construct(id=0, headline="Tanker attacked", similar_events=None)
    monkeypatch.setattr(news, "build_news_analog_memory", AsyncMock(return_value=memory))
    monkeypatch.setattr(news, "_hydrate_events", AsyncMock(return_value=[shown]))

    [item] = TestClient(app).get("/api/news/events").json()

    assert item["similar_events"]["horizons"]["3d"]["history"]["event_count"] == 8
    assert item["similar_events"]["horizons"]["3d"]["is_over"] is False
    assert item["similar_events"]["horizons"]["3d"]["actual_return_pct"] is None
    assert len(item["similar_events"]["analogs"]) == 5
    assert forecast_fields(item) == {"llm_confidence"}  # How sure the AI is of the direction of the news itself


@pytest.mark.parametrize("direction, label", [
    (0.9, "Mostly bullish headlines"), (-0.9, "Mostly bearish headlines"), (0.1, "Mixed headlines"),
])
def test_news_pressure_says_what_the_headlines_say(direction, label):
    headlines = [SimpleNamespace(effective_direction=direction, prior_rank_score=80.0)] * 2
    assert measure_news_pressure(headlines).label == label


def test_a_day_without_news_is_not_called_mixed():
    assert measure_news_pressure([]).label == "No headlines"


# ── The AI briefing ──────────────────────────────────────────────────────


def spike_outlook(session_day, better_than_guess: float = 10.9) -> dict:
    return {
        "latest": {
            "target_date": session_day.isoformat(), "threshold_pct": 3.1, "headline_model": "stage2",
            "probabilities_pct": {"climatology": 20.0, "stage1": 24.0, "stage2": 31.5},
        },
        "backtest": {"n": 500, "skill_pct": {"stage1": 6.0, "stage2": better_than_guess}},
    }


@pytest.fixture
def agent_context(monkeypatch, database):
    """Ask for the analyst's context, with this answer of the spike outlook."""
    monkeypatch.setattr(agent_intel, "load_fleet_status", AsyncMock(return_value=FleetStatus(
        total_vessels=1, in_transit=1, at_port=0, waiting=0, stopped_at_sea=0, state_unknown=0, currently_dark=0,
        silent_unclear=0, out_of_range=0, silent_not_judged=0, loaded=1, ballast=0)))
    monkeypatch.setattr(agent_intel, "count_ongoing_meetings", AsyncMock(return_value=0))
    monkeypatch.setattr(agent_intel, "load_cargo_moved", AsyncMock(return_value=(0, 0.0)))
    monkeypatch.setattr(agent_intel, "load_counted_days", AsyncMock(return_value={}))
    monkeypatch.setattr(agent_intel, "_build_impact_matrix", AsyncMock(return_value=SimpleNamespace(rows=[])))

    def ask(**outlook) -> dict:
        monkeypatch.setattr(agent_intel, "build_spike_outlook", AsyncMock(**outlook))
        reply = TestClient(app).get("/api/agent-intel/context")
        assert reply.status_code == 200
        return reply.json()

    return ask


def test_analyst_gets_the_big_move_chance_with_its_normal_rate_and_no_other_forecast(agent_context):
    today = NOW.date()
    context = agent_context(return_value=spike_outlook(today))
    assert context["spike_outlook"] == {
        "session_date": today.isoformat(), "big_move_from_pct": 3.1, "chance_pct": 31.5, "simple_guess_pct": 20.0,
        "backtest_sessions": 500, "better_than_simple_guess_pct": 10.9,
    }
    assert forecast_fields(context) == set()


@pytest.mark.parametrize("outlook", [
    {"return_value": spike_outlook(NOW.date() - timedelta(days=1))},  # That session is over
    {"return_value": spike_outlook(NOW.date(), better_than_guess=-1.0)},
    {"return_value": {"latest": None, "backtest": {"n": 0}}},
    {"side_effect": RuntimeError("no prices")},
])
def test_analyst_gets_no_chance_when_there_is_no_good_one(agent_context, outlook):
    assert agent_context(**outlook)["spike_outlook"] is None


@pytest.mark.parametrize("path", ["/api/agent-intel/briefings", "/api/agent-intel/briefings/latest"])
def test_only_briefings_from_the_current_context_are_served(database, path):
    """The database part of this rule is tested in tests/data_checks/test_briefings_shown.py."""
    assert TestClient(app).get(path).status_code == 200
    [query] = database.queries
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert f"->> 'context_version') = '{BRIEFING_CONTEXT_VERSION}'" in sql


@pytest.fixture
def briefing_script():
    spec = importlib.util.spec_from_file_location("run_market_briefing", AGENTS / "run_market_briefing.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def test_analyst_reads_the_big_move_chance_before_the_text_is_cut_and_never_an_old_forecast(monkeypatch, briefing_script):
    sent = {}

    def reply(_url, payload=None, **_):
        sent.update(payload)
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(briefing_script, "http_json", reply)
    old_backend = {"forecast_ml": {"verdict": "Bullish"}, "news_intel": "x" * 40_000, "spike_outlook": {"chance_pct": 31.5}}
    briefing_script.call_llm_analyst("rules", old_backend, ("url", "key", "model"))
    question = sent["messages"][1]["content"]
    assert '"chance_pct": 31.5' in question
    assert "forecast_ml" not in question and "Bullish" not in question


@pytest.mark.parametrize("context_version", [BRIEFING_CONTEXT_VERSION, None])
def test_script_stores_the_version_of_the_context_it_read(monkeypatch, tmp_path, briefing_script, context_version):
    """A backend from before the removal sends no version, so its briefing stays hidden."""
    posted = {}
    monkeypatch.setattr(briefing_script, "resolve_llm_providers", lambda _preferred: [])

    def http_json(_url, method="GET", payload=None, **_):
        if method == "POST":
            posted.update(payload)
        return {"context_version": context_version} if context_version else {}

    monkeypatch.setattr(briefing_script, "http_json", http_json)
    monkeypatch.setattr("sys.argv", [
        "run", "--api-base-url", "http://test", "--output", str(tmp_path / "briefing.md"), "--post-briefing",
    ])
    assert briefing_script.main() == 0
    assert posted["context_snapshot"]["context_version"] == context_version
    assert "market_bias" not in posted and "confidence" not in posted


def test_prompt_forbids_own_forecasts_and_names_no_removed_one():
    prompt = (AGENTS / "market_analyst.md").read_text()
    assert "Give **no** price target, price range, expected move, chance of a move or predicted direction" in prompt
    for removed in ("forecast_ml", "market_bias", "confidence", "4-Pillar", "HAR-OVX", "Spike Radar", "chance of a ±"):
        assert removed not in prompt


def test_json_reply_of_the_analyst_is_read(briefing_script):
    raw = '### Executive Summary\n\nBrent rose.\n\nBRIEFING_JSON: ' + json.dumps(
        {"market_bias": "bullish", "confidence": 0.9, "executive_summary": "Brent rose.", "key_points": ["a"], "watch_items": []}
    )
    _, structured = briefing_script.parse_briefing_output(raw)
    assert structured == {"executive_summary": "Brent rose.", "key_points": ["a"], "watch_items": []}
