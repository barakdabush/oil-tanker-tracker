"""The API is public, so a route that changes data or starts a heavy job must ask for the admin token."""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.debug import require_debug_token
from app.config import settings
from app.main import app

# These check something else, or change nothing
OPEN_ROUTES = {
    "/api/vessels/estimated-routes",  # Only calculates
    "/api/agent-intel/briefings",  # Has its own token (AGENT_BRIEFING_TOKEN)
    "/api/forecast/upload-deep-model",  # Checks the admin token itself
}
JOBS = [
    "/api/chokepoints/recalculate",
    "/api/global-oil-features/recalculate",
    "/api/news/refresh",
    "/api/news/recompute",
    "/api/news/score-impacts",
    "/api/vessels/cleanup-positions",
    "/api/vessels/cleanup-duplicates",
    "/api/vessels/cleanup-synthetic-duplicates",
    "/api/forecast/retrain",
    "/api/forecast/backfill-bars",
    "/api/forecast/backfill-macro",
    "/api/forecast/upload-deep-model",
]


def test_every_route_that_can_change_something_asks_for_the_admin_token():
    unprotected = [
        route.path
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.methods - {"GET", "HEAD", "OPTIONS"}
        and require_debug_token not in [d.call for d in route.dependant.dependencies]
    ]
    assert set(unprotected) == OPEN_ROUTES


@pytest.mark.parametrize("path", JOBS)
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_a_job_does_not_start_without_the_token(monkeypatch, path, headers):
    monkeypatch.setattr(settings, "ADMIN_DEBUG_TOKEN", "secret-token")
    monkeypatch.setenv("ADMIN_DEBUG_TOKEN", "secret-token")
    assert TestClient(app).post(path, headers=headers).status_code == 401
