"""The data quality tab's counts of cargo capacity and cargo on board."""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import data_quality
from app.database import get_db


def _ship(**fields):
    ship = dict(name="ATLAS", length=183.0, beam=32.0, draft=None, max_draft=None, dwt=50_000.0, dwt_source="registry",
                is_gas_carrier=None, cargo_status="laden", own_empty_draft=None, own_full_draft=None)
    return SimpleNamespace(**(ship | fields))


SHIPS = [
    _ship(),  # Registered capacity, laden: weighed
    _ship(dwt_source="sister_ships"),  # Estimated capacity, weighed
    _ship(dwt_source=None, cargo_status="unknown"),  # Our guess is not a capacity we know
    _ship(name="ATLAS GAS"),
]


class _Database:
    async def execute(self, query):
        return SimpleNamespace(all=lambda: SHIPS)


def test_endpoint_splits_capacity_and_cargo_by_what_we_know(monkeypatch):
    monkeypatch.setattr(data_quality, "_cached", None)
    app = FastAPI()
    app.include_router(data_quality.router)
    app.dependency_overrides[get_db] = _Database

    body = TestClient(app).get("/cargo").json()

    expected = dict(ships=4, capacity_sourced=2, capacity_estimated=1, capacity_unknown=1,
                    cargo_estimated=2, cargo_gas=1, cargo_unknown=1)
    assert body["total"] == {"size_class": None} | expected
    assert body["sizes"] == [{"size_class": "MR"} | expected]
