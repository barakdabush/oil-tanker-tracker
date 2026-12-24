"""Tests for the minimal data-accuracy fixes: inland-barge filter, volume health, dark-gap restarts."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import Column, Float, Integer, MetaData, Table, create_engine, select, text

from app.api.system import _volume_status
from app.services import dark_fleet_detector as dfd
from app.utils.port_zones import (
    COMMERCIAL_TANKER_SQL_PREDICATE,
    MIN_COMMERCIAL_TANKER_DWT,
    MIN_COMMERCIAL_TANKER_LENGTH_M,
    commercial_tanker_filter,
    is_inland_tank_barge,
)

# (id, length, beam, dwt, expected_kept)
VESSELS = [
    (1, 110.0, 11.45, 3500.0, False),   # Rhine tank barge with DWT above the old 3000 override
    (2, 86.0, 9.5, None, False),         # small inland barge, no DWT
    (3, 330.0, 60.0, 300000.0, True),    # VLCC
    (4, 90.0, 14.0, 4000.0, True),       # small seagoing coastal tanker (beam too wide for barge)
    (5, 120.0, 11.0, 12000.0, True),     # narrow but DWT says seagoing -> keep (bad AIS beam)
    (6, None, None, None, True),         # unknown dimensions are never excluded
    (7, 110.0, None, None, True),        # missing beam never matches the barge rule
    (8, 40.0, 8.0, None, False),         # harbor craft (< 60 m), excluded as before
]


@pytest.mark.parametrize("vid,length,beam,dwt,kept", VESSELS)
def test_is_inland_tank_barge(vid, length, beam, dwt, kept):
    if length is not None and length < 60:
        return  # harbor craft is handled by the length rule, not the barge rule
    assert is_inland_tank_barge(length, beam, dwt) is (not kept)


@pytest.fixture()
def vessel_table():
    engine = create_engine("sqlite://")
    meta = MetaData()
    table = Table("v", meta, Column("id", Integer, primary_key=True),
                  Column("length", Float), Column("beam", Float), Column("dwt", Float))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(table.insert(), [dict(id=v[0], length=v[1], beam=v[2], dwt=v[3]) for v in VESSELS])
    return engine, table


def test_sqlalchemy_and_raw_sql_filters_agree(vessel_table):
    engine, table = vessel_table
    expected = {v[0] for v in VESSELS if v[4]}
    with engine.connect() as conn:
        orm_ids = set(conn.execute(select(table.c.id).where(commercial_tanker_filter(table.c))).scalars())
        raw_ids = set(conn.execute(
            text(f"SELECT id FROM v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE}"),
            {"min_tanker_length_m": MIN_COMMERCIAL_TANKER_LENGTH_M, "min_tanker_dwt": MIN_COMMERCIAL_TANKER_DWT},
        ).scalars())
    assert orm_ids == expected
    assert raw_ids == expected


@pytest.mark.parametrize("fresh,c24,prev,expected", [
    ("healthy", 1000, 7000, "healthy"),     # on baseline
    ("healthy", 300, 7000, "degraded"),     # partial outage (< 40%)
    ("healthy", 3500, 7000, "degraded"),    # over-counting (> 3x)
    ("healthy", 5, 0, "healthy"),           # no baseline yet
    ("stale", 0, 7000, "stale"),            # freshness problems win
    ("empty", 0, 0, "empty"),
])
def test_volume_status(fresh, c24, prev, expected):
    assert _volume_status(fresh, c24, prev) == expected


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalars(self):
        return SimpleNamespace(all=lambda: self._value)

    def scalar_one_or_none(self):
        return self._value

    def all(self):  # ports / schedules / track queries made while judging long silences
        return self._value if isinstance(self._value, list) else []


class _FakeSession:
    def __init__(self, vessels, gap):
        self._results = [vessels, [gap] if gap else []]
        self.added = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _query, _params=None):
        return _FakeResult(self._results.pop(0) if self._results else [])

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        pass


def _vessel(last_seen):
    return SimpleNamespace(
        mmsi=1, name="T", last_seen=last_seen, last_lat=25.0, last_lon=56.0, last_speed=None, last_course=None,
        operational_state="dark", state_reason=None,
    )


@pytest.fixture(autouse=True)
def _no_coverage_grid(monkeypatch):
    """These tests cover gap escalation; with no coverage grid every long silence stays dark."""
    from app.utils.ais_coverage_grid import CoverageGrid

    async def _empty_grid(self, session, force=False):
        return CoverageGrid(frozenset())

    monkeypatch.setattr(dfd.DarkFleetDetector, "refresh_coverage", _empty_grid)


@pytest.mark.asyncio
async def test_open_gap_keeps_escalating_after_restart(monkeypatch):
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    gap = SimpleNamespace(mmsi=1, status="monitoring", motion_source=None)
    session = _FakeSession([_vessel(start - timedelta(hours=30))], gap)
    monkeypatch.setattr(dfd, "APP_START_TIME", start)
    monkeypatch.setattr(dfd, "async_session", lambda: session)
    await dfd.DarkFleetDetector().detect()
    assert gap.status == "extended_dark"
    assert gap.silence_reason == "coverage_unknown" and gap.motion_source == "none"


@pytest.mark.asyncio
async def test_no_new_gap_for_vessel_last_seen_before_restart(monkeypatch):
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    session = _FakeSession([_vessel(start - timedelta(hours=30))], None)
    monkeypatch.setattr(dfd, "APP_START_TIME", start)
    monkeypatch.setattr(dfd, "async_session", lambda: session)
    await dfd.DarkFleetDetector().detect()
    assert session.added == []
