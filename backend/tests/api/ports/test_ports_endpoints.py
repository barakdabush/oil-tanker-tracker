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

    def scalar(self):
        return self._scalar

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
        ballast_waiting_count=2,
        unknown_cargo_waiting_count=2,
        wait_known_count=11,
        avg_wait_hours=18.5,
        median_wait_hours=14.0,
        p90_wait_hours=41.2,
        max_wait_hours=62.3,
        total_dwt_waiting=1850000,
        total_dwt_berthed=620000,
        dwt_known_waiting_count=9,
        dwt_known_berthed_count=4,
        finished_berthings_7d=9,
        finished_waited_7d=5,
        finished_avg_wait_hours_7d=22.4,
        finished_median_wait_hours_7d=8.5,
        finished_p90_wait_hours_7d=55.0,
    )
    db = AsyncMock()
    today = datetime.now(timezone.utc).date()
    presence = [(42, today - timedelta(days=n), 6.0, 14.0 if n == 9 else 8.0) for n in range(1, 15)]
    db.execute = AsyncMock(side_effect=[_MockResult(rows=[row]), _MockResult(rows=presence)])

    res = await get_port_congestion(limit=50, region="Middle East", search="Fuj", db=db)

    assert len(res) == 1
    item = res[0]
    assert item["port_id"] == 42
    assert item["name"] == "Fujairah"
    assert item["total_count"] == 15
    assert item["anchored_waiting_count"] == 11
    assert item["laden_waiting_count"] == 7
    assert item["ballast_waiting_count"] == 2
    assert item["unknown_cargo_waiting_count"] == 2
    assert item["wait_known_count"] == 11
    assert item["avg_wait_hours"] == 18.5
    assert item["median_wait_hours"] == 14.0
    assert item["p90_wait_hours"] == 41.2
    assert item["max_wait_hours"] == 62.3
    assert item["total_dwt_waiting"] == 1850000.0
    assert item["dwt_known_waiting_count"] == 9
    assert item["history_days"] == 14
    assert item["utilization_pct"] == 75.0  # 15 ships now, 20 on the busiest day
    assert (item["baseline_days"], item["prev_7d_median_waiting"], item["prev_7d_median_berthed"]) == (7, 8.0, 6.0)
    assert (item["max_parallel_berths"], item["berth_utilization_pct"]) == (6, 66.7)
    assert item["finished_berthings_7d"] == 9
    assert item["finished_waited_7d"] == 5
    assert item["finished_median_wait_hours_7d"] == 8.5
    assert item["finished_p90_wait_hours_7d"] == 55.0

    # Verify SQL truthfulness invariants
    executed_sql = str(db.execute.call_args_list[0][0][0])
    assert "PERCENTILE_CONT(0.5)" in executed_sql
    assert "GREATEST(0.0," in executed_sql
    assert "HAVING COUNT(v.mmsi) > 0" in executed_sql
    assert "OR pds.utilization_pct IS NOT NULL" not in executed_sql
    assert "LEFT JOIN finished_7d f7" in executed_sql


@pytest.mark.asyncio
async def test_get_port_history_returns_daily_series():
    port = SimpleNamespace(id=42, name="Fujairah", country="UAE", region="Middle East")
    # port, day, inside, waiting, average and median wait so far, source
    ship_rows = [
        (42, date(2026, 11, 20), 3.2, 9.0, 14.2, 12.0, "history"),
        (42, date(2026, 11, 21), 5.0, 12.4, 21.6, 20.0, "history"),
    ]
    finished_rows = [
        SimpleNamespace(
            day=date(2026, 11, 21),
            berthings=6,
            waited_berthings=4,
            unknown_arrival_berthings=1,
            avg_wait_hours=19.5,
            median_wait_hours=12.0,
            p90_wait_hours=48.0,
        ),
        # A day with berthings, on which the number of ships is unknown
        SimpleNamespace(
            day=date(2026, 11, 22),
            berthings=2,
            waited_berthings=0,
            unknown_arrival_berthings=0,
            avg_wait_hours=0.2,
            median_wait_hours=0.2,
            p90_wait_hours=0.3,
        ),
    ]
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _MockResult(scalar=port), _MockResult(rows=ship_rows), _MockResult(rows=[(42, "at_port", None)]),
            _MockResult(rows=[row[:4] for row in ship_rows]), _MockResult(rows=finished_rows),
        ]
    )

    res = await get_port_history(port_id=42, days=30, db=db)

    assert res["port_id"] == 42
    assert res["name"] == "Fujairah"
    assert [d["date"] for d in res["series"]] [:3] == ["2026-11-20", "2026-11-21", "2026-11-22"]
    first, second, third, today = res["series"]
    assert (first["berthed_count"], first["anchored_waiting_count"], first["utilization_pct"]) == (3.2, 9.0, 70.1)
    assert (today["berthed_count"], today["anchored_waiting_count"]) == (1, 0)
    assert second["avg_wait_hours"] == 21.6
    assert first["berthings"] == 0 and first["finished_median_wait_hours"] is None
    assert second["berthings"] == 6
    assert second["waited_berthings"] == 4
    assert second["unknown_arrival_berthings"] == 1
    assert second["finished_median_wait_hours"] == 12.0
    assert second["finished_p90_wait_hours"] == 48.0
    assert third["berthed_count"] is None and third["utilization_pct"] is None
    assert third["finished_avg_wait_hours"] == 0.2

    finished_sql = str(db.execute.call_args_list[4][0][0])
    assert "FROM port_stays" in finished_sql
    assert "FILTER (WHERE wait_known)" in finished_sql


@pytest.mark.asyncio
async def test_get_port_vessels_sorts_waiting_longest_first_and_returns_true_total():
    now = datetime.now(timezone.utc)
    port = SimpleNamespace(id=42, name="Fujairah")
    v_berthed = SimpleNamespace(
        mmsi=111,
        name="BERTHED TANKER",
        flag="PA",
        dwt=150000,
        dwt_source="registry",
        draft=14.0,
        cargo_status="laden",
        operational_state="at_port",
        state_since=now - timedelta(hours=30),
        lying_since=None,
        lying_since_known=None,
        last_speed=0.1,
        last_seen=now - timedelta(minutes=5),
        destination="AEFJR",
    )
    v_wait_short = SimpleNamespace(
        mmsi=222,
        name="WAIT SHORT",
        flag="LR",
        dwt=110000,
        dwt_source="registry",
        draft=12.5,
        cargo_status="laden",
        operational_state="anchored_waiting",
        state_since=now - timedelta(hours=6),
        lying_since=None,
        lying_since_known=None,
        last_speed=0.2,
        last_seen=now - timedelta(minutes=3),
        destination="AEFJR",
    )
    v_wait_long = SimpleNamespace(
        mmsi=333,
        name="WAIT LONG",
        flag="MH",
        dwt=300000,
        dwt_source="registry",
        draft=20.0,
        cargo_status="laden",
        operational_state="anchored_waiting",
        state_since=now - timedelta(hours=24),
        lying_since=None,
        lying_since_known=None,
        last_speed=0.0,
        last_seen=now - timedelta(minutes=2),
        destination="AEFJR",
    )

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _MockResult(scalar=port),
            _MockResult(scalar=413),
            _MockResult(rows=[v_berthed, v_wait_short, v_wait_long]),
        ]
    )

    res = await get_port_vessels(port_id=42, limit=100, db=db)

    assert res["total"] == 413
    assert res["returned"] == 3
    assert [v["mmsi"] for v in res["vessels"]] == [333, 222, 111]
    assert res["vessels"][0]["wait_hours"] >= 23.9
    assert res["vessels"][1]["wait_hours"] >= 5.9

    # Verify the vessels SELECT orders in SQL before applying LIMIT
    vessels_stmt_sql = str(db.execute.call_args_list[2][0][0])
    assert "ORDER BY" in vessels_stmt_sql
    assert "LIMIT" in vessels_stmt_sql
    assert vessels_stmt_sql.index("ORDER BY") < vessels_stmt_sql.index("LIMIT")


@pytest.mark.asyncio
async def test_get_port_volumes_buckets_events_by_departure_day():
    from fastapi import HTTPException

    from app.api.ports import get_port_volumes

    today = datetime.now(timezone.utc).date()
    yesterday_noon = datetime.combine(today - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=12)
    db = AsyncMock()
    db.get.return_value = SimpleNamespace(id=25, name="Rotterdam", country="Netherlands", portwatch_portid=None)
    db.execute.side_effect = [
        _MockResult(rows=[
            (yesterday_noon, "unloading", 600_000.0),
            (yesterday_noon, "loading", 100_000.0),
        ]),
        _MockResult(rows=[(today - timedelta(days=2), "blind")]),
        _MockResult(rows=[yesterday_noon, yesterday_noon, yesterday_noon]),  # port call departures
        _MockResult(scalar=datetime.combine(today - timedelta(days=6), datetime.min.time(), tzinfo=timezone.utc)),
    ]

    resp = await get_port_volumes(port_id=25, days=7, db=db)

    assert resp["port_name"] == "Rotterdam" and len(resp["series"]) == 7
    by_date = {r["date"]: r for r in resp["series"]}
    y = by_date[(today - timedelta(days=1)).isoformat()]
    assert (y["discharged_bbl"], y["loaded_bbl"], y["net_bbl"]) == (600_000.0, 100_000.0, -500_000.0)
    assert by_date[(today - timedelta(days=2)).isoformat()]["coverage"] == "blind"
    assert resp["summary"]["role"] == "import"
    assert y["calls_seen"] == 3
    assert resp["external"] is None

    db.execute.side_effect = None
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc:
        await get_port_volumes(port_id=999, days=7, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_get_port_volumes_adds_portwatch_benchmark():
    from app.api.ports import get_port_volumes
    from app.utils.cargo import CRUDE_BARRELS_PER_TONNE

    today = datetime.now(timezone.utc).date()
    d2 = today - timedelta(days=2)
    d2_noon = datetime.combine(d2, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=12)
    db = AsyncMock()
    db.get.return_value = SimpleNamespace(id=9, name="Fujairah", country="UAE", portwatch_portid="port362")
    pw_row = SimpleNamespace(date=d2, portname="Fujairah", portcalls_tanker=4, import_tanker_t=0.0, export_tanker_t=100_000.0)
    db.execute.side_effect = [
        _MockResult(rows=[(d2_noon, "loading", 650_000.0)]),
        _MockResult(rows=[]),
        _MockResult(rows=[d2_noon]),
        _MockResult(scalar=datetime.combine(today - timedelta(days=6), datetime.min.time(), tzinfo=timezone.utc)),
        _MockResult(rows=[pw_row]),
        _MockResult(scalar=d2),
    ]

    resp = await get_port_volumes(port_id=9, days=7, db=db)

    ext = resp["external"]
    assert ext["source"] == "IMF PortWatch" and ext["latest_date"] == d2.isoformat()
    day = {r["date"]: r for r in resp["series"]}[d2.isoformat()]
    assert day["ext_loaded_bbl"] == pytest.approx(100_000.0 * CRUDE_BARRELS_PER_TONNE)
    assert day["ext_tanker_calls"] == 4
    assert {r["date"]: r for r in resp["series"]}[today.isoformat()]["ext_loaded_bbl"] is None
    assert ext["comparison"]["days"] == 1
    assert ext["comparison"]["loaded_ratio"] == round(650_000.0 / (100_000.0 * CRUDE_BARRELS_PER_TONNE), 2)


@pytest.mark.asyncio
async def test_get_port_volumes_marks_days_before_the_port_was_tracked_blind():
    """A port added to our AIS areas mid-window: earlier zeros are 'not seen', not 'nothing moved'."""
    from app.api.ports import get_port_volumes

    today = datetime.now(timezone.utc).date()
    first_seen = datetime.combine(today - timedelta(days=2), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=9)
    db = AsyncMock()
    db.get.return_value = SimpleNamespace(id=30, name="Mongstad", country="Norway", portwatch_portid=None)
    db.execute.side_effect = [
        _MockResult(rows=[]),
        _MockResult(rows=[(today - timedelta(days=d), "ok") for d in range(7)]),
        _MockResult(rows=[]),
        _MockResult(scalar=first_seen),
    ]

    resp = await get_port_volumes(port_id=30, days=7, db=db)

    assert resp["tracked_since"] == (today - timedelta(days=2)).isoformat()
    cov = [r["coverage"] for r in resp["series"]]
    assert cov[:4] == ["blind"] * 4 and cov[4:] == ["ok"] * 3
    assert resp["summary"]["blind_days"] == 4

    # Never a tanker in the window: every day blind.
    db.execute.side_effect = [_MockResult(rows=[]), _MockResult(rows=[]), _MockResult(rows=[]), _MockResult(scalar=None)]
    resp = await get_port_volumes(port_id=30, days=7, db=db)
    assert resp["tracked_since"] is None and resp["summary"]["blind_days"] == 7
