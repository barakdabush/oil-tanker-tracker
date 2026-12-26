"""Tests for the minimal data-accuracy fixes: inland-barge filter, volume health, dark-gap restarts."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import BigInteger, Column, Float, Integer, MetaData, Table, create_engine, select, text

from app.api.system import _volume_status
from app.services import dark_fleet_detector as dfd
from app.utils.port_zones import (
    COMMERCIAL_TANKER_SQL_PREDICATE,
    commercial_tanker_filter,
    is_inland_tank_barge,
)
from tests.data_checks.barge_ships import ALL_COMBINATIONS, is_shown

IMO = 9308065  # Passes the check digit
# (length, beam, dwt, imo, shown)
VESSELS = [
    (110.0, 11.45, 3500.0, None, False),   # Rhine tank barge with DWT above the old 3000 override
    (86.0, 9.5, None, None, False),        # small inland barge, no DWT
    (330.0, 60.0, 300000.0, None, True),   # VLCC
    (90.0, 14.0, 4000.0, None, True),      # small seagoing coastal tanker (beam too wide for barge)
    (120.0, 11.0, 12000.0, None, True),    # narrow but DWT says seagoing -> keep (bad AIS beam)
    (None, None, None, None, True),        # unknown dimensions are never excluded
    (110.0, None, None, None, True),       # missing beam never matches the barge rule
    (None, 12.0, None, None, True),        # nor a missing length
    (40.0, 8.0, None, None, False),        # harbor craft (< 60 m), excluded as before
    (110.0, 12.0, None, None, False),      # BANCO: AIS sends whole metres, so 11.45 m arrives as 12 m
    (135.0, 12.0, 3000.0, 1310720, False),  # NADUAH: sends a number that is no IMO number
    (110.0, 12.0, None, 0, False),
    (110.0, 12.0, None, IMO, True),        # a sea-going ship of that width
    (110.0, 11.45, None, IMO, False),      # up to 11.5 m the IMO number does not matter
    (110.0, 13.0, None, None, True),
    (136.0, 12.0, None, None, True),
    (110.0, 12.0, 8000.0, None, True),
]


@pytest.mark.parametrize("length,beam,dwt,imo,shown", VESSELS)
def test_is_inland_tank_barge(length, beam, dwt, imo, shown):
    if length is not None and length < 60:
        return  # harbor craft is handled by the length rule, not the barge rule
    assert is_inland_tank_barge(length, beam, dwt, imo=imo) is (not shown)


def test_sql_filters_agree_with_python():
    """The filter, its raw SQL form and the Python rule, over many sizes and numbers."""
    engine = create_engine("sqlite://")
    table = Table("v", MetaData(), Column("id", Integer, primary_key=True), Column("length", Float), Column("beam", Float),
                  Column("dwt", Float), Column("imo", BigInteger))
    table.metadata.create_all(engine)
    ships = [ship[:4] for ship in VESSELS] + ALL_COMBINATIONS
    with engine.begin() as conn:
        conn.execute(table.insert(), [
            {"id": i, "length": length, "beam": beam, "dwt": dwt, "imo": imo} for i, (length, beam, dwt, imo) in enumerate(ships)
        ])
        in_filter = set(conn.execute(select(table.c.id).where(commercial_tanker_filter(table.c))).scalars())
        in_raw_sql = set(conn.execute(text(f"SELECT id FROM v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE}")).scalars())
    assert in_filter == in_raw_sql == {i for i, ship in enumerate(ships) if is_shown(*ship)}
    assert {i for i, ship in enumerate(VESSELS) if ship[4]} == {i for i in in_filter if i < len(VESSELS)}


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
