"""The oil flow chart: its extra series, and that one failing series does not empty the others."""

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import ProgrammingError

from app.api.analytics import get_oil_flow_pulse, get_oil_on_water
from app.utils.oil_on_water import FleetVessel, estimate_oil_on_water

TODAY = datetime.now(timezone.utc).date()
YESTERDAY = TODAY - timedelta(days=1)
SERIES = {
    "cargo_events": [SimpleNamespace(day=YESTERDAY, bbl=2_500_000.0)],
    "oil_market_snapshots": [SimpleNamespace(day=YESTERDAY, floating_storage_vessels=4, dark_vessels=600)],
    "market_bars_daily": [SimpleNamespace(day=YESTERDAY, close=71.234)],
}
FLEET = {  # state -> its ships, as (cargo status, hours since last heard)
    "in_transit_laden": [("laden", 1.0)] * 3,
    "in_transit_ballast": [("ballast", 1.0)] * 2,
    "floating_storage": [("laden", 2.0)],
    "anchored_waiting": [("laden", 1.0)],
    "sts_transfer": [("laden", 1.0)],
    "dark": [("laden", 30.0), ("laden", 0.1)],  # The second one is heard again, but not classified yet
    "out_of_range": [("laden", 40.0)],
}
STOCK_PARTS = (
    "floating_storage_vessels", "floating_storage_mbbl", "in_transit_laden_vessels", "in_transit_laden_mbbl", "silent_vessels", "silent_mbbl"
)


def _estimate():
    ships = [(state, *ship) for state, group in FLEET.items() for ship in group]
    return estimate_oil_on_water([
        FleetVessel(
            mmsi=mmsi, length_m=330.0, beam_m=60.0, dwt=300_000.0, draft_m=20.0 if cargo == "laden" else 10.0, own_empty_draft=None,
            own_full_draft=None, cargo_status=cargo, operational_state=state, age_hours=age, gap_status="dark" if state == "dark" else None,
        )
        for mmsi, (state, cargo, age) in enumerate(ships)
    ])


def _snapshot(without=()):
    estimate = _estimate()
    detail = {name: value for name, value in estimate.as_dict().items() if name not in without}
    return SimpleNamespace(time=datetime(2026, 12, 29, 10, tzinfo=timezone.utc), total_bbl=estimate.total_bbl, detail=detail)


class _FakeDB:
    """Like PostgreSQL: after a failed query every later one fails too, unless a savepoint is rolled back."""

    def __init__(self, failing=None, oil_snapshot=None):
        self.failing, self.aborted, self.oil_snapshot = failing, False, oil_snapshot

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
        return SimpleNamespace(all=lambda: rows, one=lambda: (None, None), scalar_one_or_none=lambda: self.oil_snapshot)


@pytest.fixture(autouse=True)
def counted_days(monkeypatch):
    """{chokepoint id: the days that have a number}"""
    days = {}

    async def load(_db, _since):
        return days

    monkeypatch.setattr("app.api.analytics.load_counted_days", load)
    return days


@pytest.fixture(autouse=True)
def coverage_steps(monkeypatch):
    """The days on which we heard far more or fewer ships"""
    days = set()

    async def load(_db, since):
        all_days = [since + timedelta(days=n) for n in range((TODAY - since).days)]
        return [(SimpleNamespace(day=day), day in days) for day in all_days]

    monkeypatch.setattr("app.api.analytics.load_days", load)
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


async def _headline(oil_snapshot):
    db = _FakeDB(oil_snapshot=oil_snapshot)
    return (await get_oil_flow_pulse(days=30, chokepoint_id=None, db=db))["headline"]


def test_the_parts_by_state_add_up_to_the_total():
    estimate = _estimate()
    assert sum(part["bbl"] for part in estimate.by_state.values()) == pytest.approx(estimate.total_bbl)
    assert {state: part["ships"] for state, part in estimate.by_state.items()} == {
        "in_transit_laden": 3, "in_transit_ballast": 2, "floating_storage": 1, "anchored_waiting": 1, "sts_transfer": 1,
        "dark": 1, "unknown": 1, "out_of_range": 1,
    }


@pytest.mark.asyncio
async def test_the_oil_at_sea_is_the_same_as_on_the_oil_on_water_card():
    snapshot = _snapshot()
    headline = await _headline(snapshot)
    card = await get_oil_on_water(days=30, db=_FakeDB(oil_snapshot=snapshot))
    assert headline["oil_on_water_as_of"] == card["as_of"]
    assert headline["oil_on_water_mbbl"] == pytest.approx(card["current"]["total_bbl"] / 1e6, abs=0.01)
    parts = card["current"]["by_state"]
    assert headline["in_transit_laden_mbbl"] == pytest.approx(parts["in_transit_laden"]["bbl"] / 1e6, abs=0.01) and headline["in_transit_laden_mbbl"] > 0
    assert headline["floating_storage_mbbl"] == pytest.approx(parts["floating_storage"]["bbl"] / 1e6, abs=0.01)
    assert [headline[f"{part}_vessels"] for part in ("in_transit_laden", "floating_storage", "silent")] == [3, 1, 2]


@pytest.mark.asyncio
async def test_oil_at_sea_that_is_not_known_is_null_and_not_zero():
    old, none = await _headline(_snapshot(without=("by_state",))), await _headline(None)
    assert [old[part] for part in STOCK_PARTS] == [none[part] for part in STOCK_PARTS] == [None] * 6
    assert old["oil_on_water_mbbl"] > 0 and old["oil_on_water_as_of"].startswith("2026-12-29")
    assert none["oil_on_water_mbbl"] is None and none["oil_on_water_as_of"] is None
    no_storage = _snapshot()
    del no_storage.detail["by_state"]["floating_storage"]  # A split without such ships: now it is a real zero
    assert (await _headline(no_storage))["floating_storage_vessels"] == 0


@pytest.mark.asyncio
async def test_todays_floating_storage_is_counted_like_the_days_before(monkeypatch):
    today = SimpleNamespace(day=TODAY, floating_storage_vessels=5, dark_vessels=610)
    monkeypatch.setitem(SERIES, "oil_market_snapshots", [*SERIES["oil_market_snapshots"], today])
    result = await get_oil_flow_pulse(days=30, chokepoint_id=None, db=_FakeDB(oil_snapshot=_snapshot()))
    assert [day["floating_storage_vessels"] for day in result["daily_series"][-2:]] == [4, 5]


@pytest.mark.asyncio
@pytest.mark.parametrize("days_ago", [3, 28])  # The second change was before the first day of the chart
async def test_floating_storage_is_marked_a_week_after_our_coverage_changed(coverage_steps, days_ago):
    marked = TODAY - timedelta(days=days_ago)
    coverage_steps.add(marked - timedelta(days=7))
    result = await get_oil_flow_pulse(days=30, chokepoint_id=None, db=_FakeDB())
    assert [day["date"] for day in result["daily_series"] if day["is_floating_storage_step"]] == [str(marked)]
