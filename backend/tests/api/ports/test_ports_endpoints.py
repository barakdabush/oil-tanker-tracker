"""Unit tests for enriched /api/ports endpoints (congestion, history, vessels)."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.ports import get_port_congestion, get_port_history, get_port_vessels


class _ScalarsResult:
    def __init__(self, items):
        self._items = items

    def all(self):
        return self._items


class _MockResult:
    def __init__(self, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def all(self):
        return self._rows

    def scalars(self):
        return _ScalarsResult(self._rows)

    def scalar_one_or_none(self):
        return self._scalar


@pytest.mark.asyncio
async def test_get_port_congestion_returns_enriched_metrics():
    row = SimpleNamespace(
        id=42,
        name="Fujairah",
        country="UAE",
        region="Middle East",
        port_type="oil_terminal",
        latitude=25.12,
        longitude=56.33,
        berthed_count=4,
        anchored_waiting_count=11,
        laden_waiting_count=7,
        ballast_waiting_count=4,
        avg_wait_hours=18.5,
        max_wait_hours=62.3,
        total_dwt_waiting=1850000,
        total_dwt_berthed=620000,
        utilization_pct=78.4,
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_MockResult(rows=[row]))

    res = await get_port_congestion(limit=50, region="Middle East", search="Fuj", db=db)

    assert len(res) == 1
    item = res[0]
    assert item["port_id"] == 42
    assert item["name"] == "Fujairah"
    assert item["total_count"] == 15
    assert item["anchored_waiting_count"] == 11
    assert item["laden_waiting_count"] == 7
    assert item["ballast_waiting_count"] == 4
    assert item["avg_wait_hours"] == 18.5
    assert item["max_wait_hours"] == 62.3
    assert item["total_dwt_waiting"] == 1850000.0
    assert item["utilization_pct"] == 78.4


@pytest.mark.asyncio
async def test_get_port_history_returns_daily_series():
    port = SimpleNamespace(id=42, name="Fujairah", country="UAE", region="Middle East")
    stat_rows = [
        SimpleNamespace(
            stat_date=date(2026, 11, 20),
            berthed_count=3,
            anchored_waiting_count=9,
            avg_wait_hours=14.2,
            utilization_pct=70.0,
        ),
        SimpleNamespace(
            stat_date=date(2026, 11, 21),
            berthed_count=5,
            anchored_waiting_count=12,
            avg_wait_hours=21.6,
            utilization_pct=85.0,
        ),
    ]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_MockResult(scalar=port), _MockResult(rows=stat_rows)])

    res = await get_port_history(port_id=42, days=30, db=db)

    assert res["port_id"] == 42
    assert res["name"] == "Fujairah"
    assert len(res["series"]) == 2
    assert res["series"][0]["date"] == "2026-11-20"
    assert res["series"][1]["avg_wait_hours"] == 21.6


@pytest.mark.asyncio
async def test_get_port_vessels_sorts_waiting_longest_first():
    now = datetime.now(timezone.utc)
    port = SimpleNamespace(id=42, name="Fujairah")
    v_berthed = SimpleNamespace(
        mmsi=111,
        name="BERTHED TANKER",
        flag="PA",
        dwt=150000,
        draft=14.0,
        cargo_status="laden",
        operational_state="at_port",
        state_since=now - timedelta(hours=30),
        last_speed=0.1,
        last_seen=now - timedelta(minutes=5),
        destination="AEFJR",
    )
    v_wait_short = SimpleNamespace(
        mmsi=222,
        name="WAIT SHORT",
        flag="LR",
        dwt=110000,
        draft=12.5,
        cargo_status="laden",
        operational_state="anchored_waiting",
        state_since=now - timedelta(hours=6),
        last_speed=0.2,
        last_seen=now - timedelta(minutes=3),
        destination="AEFJR",
    )
    v_wait_long = SimpleNamespace(
        mmsi=333,
        name="WAIT LONG",
        flag="MH",
        dwt=300000,
        draft=20.0,
        cargo_status="laden",
        operational_state="anchored_waiting",
        state_since=now - timedelta(hours=24),
        last_speed=0.0,
        last_seen=now - timedelta(minutes=2),
        destination="AEFJR",
    )

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[_MockResult(scalar=port), _MockResult(rows=[v_berthed, v_wait_short, v_wait_long])]
    )

    res = await get_port_vessels(port_id=42, limit=100, db=db)

    assert res["total"] == 3
    assert [v["mmsi"] for v in res["vessels"]] == [333, 222, 111]
    assert res["vessels"][0]["wait_hours"] >= 23.9
    assert res["vessels"][1]["wait_hours"] >= 5.9
