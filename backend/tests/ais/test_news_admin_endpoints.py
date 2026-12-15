"""The news endpoints that spend API quota or run multi-year jobs require the admin token."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import news
from app.config import settings

PROTECTED = ["/api/news/embed-backfill", "/api/news/backfill"]


@pytest.fixture
def client(monkeypatch):
    called = {"n": 0}

    class _FakeEmbedder:
        async def backfill_missing_embeddings(self, **_kw):
            called["n"] += 1
            return {"checked": 0, "embedded": 0}

    monkeypatch.setattr(news, "NewsEmbedder", _FakeEmbedder)
    monkeypatch.setattr(news, "is_embedding_configured", lambda: True)
    app = FastAPI()
    app.include_router(news.router, prefix="/api/news")
    c = TestClient(app)
    c.called = called
    return c


@pytest.mark.parametrize("path", PROTECTED)
def test_disabled_when_no_token_configured(client, monkeypatch, path):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "")
    assert client.post(path).status_code == 503


@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"X-Debug-Token": "wrong"}])
def test_rejects_missing_or_wrong_token(client, monkeypatch, path, headers):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "s3cret")
    assert client.post(path, headers=headers).status_code == 401
    assert client.called["n"] == 0


@pytest.mark.parametrize("headers", [{"Authorization": "Bearer s3cret"}, {"X-Debug-Token": "s3cret"}])
def test_embed_backfill_runs_with_valid_token(client, monkeypatch, headers):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "s3cret")
    resp = client.post("/api/news/embed-backfill?max_events=5", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["embedding_enabled"] is True
    assert client.called["n"] == 1


def test_frontend_news_actions_stay_public():
    routes = {r.path: r for r in news.router.routes}
    for path in ("/refresh", "/recompute"):
        assert not routes[path].dependencies
