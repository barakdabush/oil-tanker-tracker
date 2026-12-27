"""The oil flow chart: its extra series, and that one failing series does not empty the others."""

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import ProgrammingError

from app.api.analytics import get_oil_flow_pulse

TODAY = datetime.now(timezone.utc).date()
YESTERDAY = TODAY - timedelta(days=1)
SERIES = {
    "cargo_events": [SimpleNamespace(day=YESTERDAY, bbl=2_500_000.0)],
    "oil_market_snapshots": [SimpleNamespace(day=YESTERDAY, floating_storage_vessels=4, dark_vessels=600)],
    "market_bars_daily": [SimpleNamespace(day=YESTERDAY, close=71.234)],
}
NO_SHIPS = SimpleNamespace(
    floating_storage_vessels=0, floating_storage_bbl=0, in_transit_laden_vessels=0, in_transit_laden_bbl=0
)


class _FakeDB:
    """Like PostgreSQL: after a failed query every later one fails too, unless a savepoint is rolled back."""

    def __init__(self, failing=None):
        self.failing, self.aborted = failing, False

    @asynccontextmanager
    async def begin_nested(self):
        try:
            yield
        except Exception:
            self.aborted = False
            raise

    async def execute(self, query, params=None):
        sql = str(query.compile(dialect=postgresql.dialect()))
        table = next((name for name in SERIES if f"FROM {name}" in sql), None)
        if self.aborted or (table and table == self.failing):
            self.aborted = True
            raise ProgrammingError(sql, params, Exception("column does not exist"))
        rows = SERIES.get(table, [])
        only_row = (None, None) if "FROM oil_on_water_snapshots" in sql else NO_SHIPS
        return SimpleNamespace(all=lambda: rows, one=lambda: only_row)


@pytest.fixture(autouse=True)
def counted_days(monkeypatch):
    """{chokepoint id: the days that have a number}"""
    days = {}

    async def load(_db, _since):
        return days

    monkeypatch.setattr("app.api.analytics.load_counted_days", load)
    return days


async def _yesterday(db):
    result = await get_oil_flow_pulse(days=30, chokepoint_id=None, db=db)
    return next(day for day in result["daily_series"] if day["date"] == str(YESTERDAY))


@pytest.mark.asyncio
async def test_port_cargo_fleet_counts_and_brent_are_filled():
    day = await _yesterday(_FakeDB())
    assert (day["cargo_events_mbbl"], day["floating_storage_vessels"]) == (2.5, 4)
    assert (day["dark_vessels"], day["brent_close"]) == (600, 71.23)


@pytest.mark.asyncio
async def test_a_failing_series_leaves_the_others_and_is_logged(caplog):
    with caplog.at_level(logging.ERROR):
        day = await _yesterday(_FakeDB(failing="cargo_events"))
    assert (day["cargo_events_mbbl"], day["dark_vessels"], day["brent_close"]) == (0.0, 600, 71.23)
    assert "no port cargo" in caplog.text


@pytest.mark.asyncio
async def test_a_day_without_a_count_is_unknown_and_not_zero(counted_days):
    assert (await _yesterday(_FakeDB()))["total_transits"] is None
    counted_days[1] = {YESTERDAY}
    assert (await _yesterday(_FakeDB()))["total_transits"] == 0
