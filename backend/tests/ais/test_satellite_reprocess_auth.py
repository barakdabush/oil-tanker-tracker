"""Reprocessing spends Copernicus quota, so only the admin token may trigger it."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import satellite
from app.config import settings


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "secret-token")
    monkeypatch.setattr(settings, "SENTINEL1_ENABLED", True)
    monkeypatch.setattr(settings, "CDSE_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "CDSE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(
        satellite.Sentinel1SARDetector, "reprocess_scenes", AsyncMock(return_value={"reprocessed": 0})
    )
    app = FastAPI()
    app.include_router(satellite.router, prefix="/api/satellite")
    return TestClient(app)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_reprocess_rejects_callers_without_the_token(client, headers):
    assert client.post("/api/satellite/reprocess", headers=headers).status_code == 401
    satellite.Sentinel1SARDetector.reprocess_scenes.assert_not_awaited()


def test_reprocess_runs_with_the_token(client):
    response = client.post("/api/satellite/reprocess", headers={"X-Debug-Token": "secret-token"})

    assert response.status_code == 200
    satellite.Sentinel1SARDetector.reprocess_scenes.assert_awaited_once()
