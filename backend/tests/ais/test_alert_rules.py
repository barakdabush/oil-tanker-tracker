"""Alert rules: when a change raises an alert, when it ends, and who may change rules."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import alert_rules
from app.config import settings
from app.database import get_db
from app.services import alert_measurements, alert_rule_evaluator
from app.types.alert_rules import Measurement
from app.utils.alert_rules import change_exceeds, measured_change

NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "change, direction, raised",
    [(6.0, "up", True), (5.9, "up", False), (-9.0, "up", False), (-6.0, "down", True), (-9.0, "any", True)],
)
def test_direction_and_threshold(change, direction, raised):
    assert change_exceeds(change, direction, 6.0) is raised


def test_open_alert_survives_a_dip_just_below_the_threshold():
    assert change_exceeds(5.0, "up", 6.0, already_open=True)
    assert not change_exceeds(4.7, "up", 6.0, already_open=True)


def test_percent_change_needs_a_meaningful_baseline():
    assert measured_change(Measurement(1, "Houston", 0.6, 0.2), "port_wait_hours", "percent") is None
    assert measured_change(Measurement(1, "Singapore", 15.0, 10.0), "port_wait_hours", "percent") == 50.0
    assert measured_change(Measurement(1, "Houston", 0.6, 0.2), "port_wait_hours", "absolute") == pytest.approx(0.4)


def _rule(**overrides):
    fields = {
        "id": 1, "metric": "port_wait_hours", "target_id": None, "direction": "any",
        "threshold": 6.0, "unit": "absolute", "enabled": True,
    }
    return SimpleNamespace(**{**fields, **overrides})


def _alert(target_id=1, last_measured_at=NOW):
    return SimpleNamespace(
        target_id=target_id, current_value=20.0, baseline_value=10.0,
        last_measured_at=last_measured_at, resolved_at=None,
    )


@pytest.fixture
def opened(monkeypatch):
    """Runs apply_rule with the given open alerts and returns the names of newly raised ones."""
    async def run(rule, measurements, open_alerts=()):
        open_alert = AsyncMock()
        monkeypatch.setattr(
            alert_rule_evaluator, "_open_alerts", AsyncMock(return_value={a.target_id: a for a in open_alerts})
        )
        monkeypatch.setattr(alert_rule_evaluator, "_open_alert", open_alert)
        await alert_rule_evaluator.apply_rule(None, rule, measurements, NOW)
        return [call.args[2].target_name for call in open_alert.await_args_list]

    return run


async def test_rule_on_all_ports_raises_only_the_changed_ones(opened):
    measurements = [Measurement(1, "Cristobal", 24.0, 14.9), Measurement(2, "Singapore", 15.8, 16.5)]
    assert await opened(_rule(), measurements) == ["Cristobal"]
    assert await opened(_rule(target_id=2), measurements) == []


async def test_open_alert_is_refreshed_then_ended(opened):
    alert = _alert()
    assert await opened(_rule(), [Measurement(1, "Cristobal", 30.0, 15.0)], [alert]) == []
    assert (alert.current_value, alert.resolved_at) == (30.0, None)

    await opened(_rule(), [Measurement(1, "Cristobal", 16.0, 15.0)], [alert])
    assert alert.resolved_at == NOW


async def test_missing_data_keeps_an_alert_open_for_a_day_only(opened):
    recent, old = _alert(1, NOW - timedelta(hours=2)), _alert(2, NOW - timedelta(hours=30))
    await opened(_rule(), [], [recent, old])
    assert (recent.resolved_at, old.resolved_at) == (None, NOW)


async def test_pausing_a_rule_ends_its_alerts(opened):
    alert = _alert()
    assert await opened(_rule(enabled=False), [], [alert]) == []
    assert alert.resolved_at == NOW


@pytest.mark.parametrize("hour, today_is_blind", [(3, False), (12, True)])
async def test_today_counts_as_blind_only_once_its_coverage_is_known(hour, today_is_blind):
    result = MagicMock()
    result.scalars.return_value.all.return_value = [NOW.date()]
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    blind_days = await alert_measurements._blind_days(db, NOW.date(), NOW.replace(hour=hour))
    assert (NOW.date() in blind_days) is today_is_blind


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "secret-token")
    app = FastAPI()
    app.include_router(alert_rules.router, prefix="/api/alerts")
    app.dependency_overrides[get_db] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize("method, path", [("POST", "/rules"), ("PATCH", "/rules/1"), ("DELETE", "/rules/1")])
def test_changing_rules_needs_the_admin_token(client, method, path):
    body = {"metric": "brent_price", "threshold": 3, "unit": "percent"}
    assert client.request(method, f"/api/alerts{path}", json=body).status_code == 401


def test_threshold_must_be_positive(client):
    response = client.post(
        "/api/alerts/rules",
        json={"metric": "brent_price", "threshold": 0},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert response.status_code == 422


async def test_port_wait_alert_compares_typical_waits_of_7_and_30_days():
    """One ship that sat for weeks must not move the number, and the usual wait covers the 30 days before."""
    def waits(is_recent, *hours):
        return [SimpleNamespace(id=7, name="Fujairah", wait_hours=h, is_recent=is_recent) for h in hours]

    blind_days = MagicMock()
    blind_days.scalars.return_value.all.return_value = []
    db = AsyncMock()
    db.execute.side_effect = [blind_days, waits(True, 10, 12, 14, 16, 900) + waits(False, 2, 4, 6, 8, 10)]

    assert await alert_measurements.measure_metric(db, "port_wait_hours", NOW) == [Measurement(7, "Fujairah", 13.0, 6.0)]
    params = db.execute.call_args.args[1]
    assert (params["current_start"], params["usual_start"]) == (NOW - timedelta(days=7), NOW - timedelta(days=37))
