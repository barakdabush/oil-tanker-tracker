"""Most common vessel paths (traffic lanes) grid.

The SQL tests need a Postgres in DATABASE_URL (e.g. the docker test DB). They work in
a TEMP vessel_positions table inside a rolled-back transaction, so real data is
never touched; without a reachable database they are skipped.
"""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.traffic_lanes import (
    DETAIL_MARGIN_DEG,
    DETAIL_TILE_DEG,
    LANES_SQL,
    LANES_TILE_SQL,
    LaneParams,
    build_response,
)


def test_build_response_scales_and_flags():
    p = LaneParams(cell_deg=0.5, max_cells=3)
    rows = [SimpleNamespace(gy=gy, gx=1, vessels=v) for gy, v in [(52, 40), (53, 10), (-3, 4)]]
    r = build_response(rows, p, datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert r["cells"][0] == {"lat": 26.0, "lon": 0.5, "vessels": 40}
    assert r["cells"][2]["lat"] == -1.5
    assert r["max_vessels"] == 40
    assert r["p90_vessels"] == 40
    assert r["truncated"] is True


def test_build_response_empty():
    r = build_response([], LaneParams(), datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert r["cells"] == [] and r["max_vessels"] == 0 and r["truncated"] is False


# --- SQL -----------------------------------------------------------------------

DB_URL = os.environ.get("DATABASE_URL", "")
NOW = datetime.now(timezone.utc)


@pytest.fixture
async def conn():
    if not DB_URL.startswith("postgresql"):
        pytest.skip("DATABASE_URL not set to a Postgres database")
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(DB_URL)
    try:
        c = await engine.connect()
    except Exception as exc:  # pragma: no cover - depends on the environment
        await engine.dispose()
        pytest.skip(f"database unreachable: {exc}")
    tx = await c.begin()
    await c.execute(text("""
        CREATE TEMP TABLE vessel_positions (
            time timestamptz NOT NULL, mmsi bigint NOT NULL,
            latitude float8 NOT NULL, longitude float8 NOT NULL, speed float8
        ) ON COMMIT DROP
    """))
    yield c
    await tx.rollback()
    await c.close()
    await engine.dispose()


async def _insert(c, mmsi, pts):
    """pts: (hours_ago, lat, lon, speed)."""
    from sqlalchemy import text

    for h, lat, lon, spd in pts:
        await c.execute(
            text("INSERT INTO vessel_positions VALUES (:t, :m, :la, :lo, :s)"),
            {"t": NOW - timedelta(hours=h), "m": mmsi, "la": lat, "lo": lon, "s": spd},
        )


def _params(p: LaneParams):
    return {
        "since": NOW - timedelta(days=p.days), "cell": p.cell_deg, "min_speed": p.min_speed_kn,
        "max_speed": p.max_speed_kn, "max_gap_s": p.max_gap_hours * 3600.0, "max_seg": p.max_segment_deg,
        "min_vessels": p.min_vessels, "max_cells": p.max_cells,
    }


async def _grid(c, p):
    rows = (await c.execute(LANES_SQL, _params(p))).all()
    return {(int(r.gy), int(r.gx)): int(r.vessels) for r in rows}


async def test_shared_lane_counts_distinct_vessels_and_fills_gaps(conn):
    # Three ships sail the same east-west lane along lat 10.1, two hours apart per
    # fix (~1° at 30 kn would be too fast; 0.5° per 2 h is 15 kn). Gaps between
    # fixes span several 0.1° cells and must still be painted.
    for m in (1, 2, 3):
        await _insert(conn, m, [(10 - i * 2, 10.15, 50.0 + i * 0.5, 15.0) for i in range(5)])
    # Ship 1 reports a lot more often in the middle; it must still count once.
    await _insert(conn, 1, [(5.9 - i * 0.01, 10.15, 50.6 + i * 0.001, 15.0) for i in range(30)])
    g = await _grid(conn, LaneParams(cell_deg=0.1, min_vessels=1))
    lane = {k: v for k, v in g.items() if k[0] == 101}
    # every cell from lon 50.0 to 52.0 is covered by all three ships
    for gx in range(500, 520):
        assert lane.get((101, gx)) == 3, gx
    assert max(g.values()) == 3


async def test_tile_grid_keeps_only_its_own_cells_and_edge_crossings(conn):
    # Three ships cross the west edge of tile (25, 55) at lat 25.51: they start
    # 0.4° outside it (inside the read margin) and sail east into it.
    for m in (31, 32, 33):
        await _insert(conn, m, [(4 - i, 25.51, 54.6 + i * 0.2, 12.0) for i in range(4)])
    # Far outside the tile and its margin: must not be read at all.
    for m in (34, 35, 36):
        await _insert(conn, m, [(2, 10.05, 10.05, 12.0), (1, 10.05, 10.25, 12.0)])
    p = LaneParams(cell_deg=0.025, min_vessels=1, tile_lat=25, tile_lon=55)
    params = _params(p) | {
        "s": 25.0, "n": 25.0 + DETAIL_TILE_DEG, "w": 55.0, "e": 55.0 + DETAIL_TILE_DEG,
        "margin": DETAIL_MARGIN_DEG,
    }
    rows = (await conn.execute(LANES_TILE_SQL, params)).all()
    g = {(int(r.gy), int(r.gx)): int(r.vessels) for r in rows}
    assert g, "lane inside the tile is missing"
    assert {gy for gy, _ in g} == {1020}  # 25.51 / 0.025
    gxs = sorted(gx for _, gx in g)
    assert gxs[0] == 2200 and gxs[-1] == 2208  # 55.0 .. 55.2, nothing west of the edge
    assert gxs == list(range(2200, 2209)) and set(g.values()) == {3}


async def test_stationary_teleport_and_long_gap_are_dropped(conn):
    # anchored: below min speed
    await _insert(conn, 10, [(3, 0.05, 0.05, 0.1), (2, 0.05, 0.06, 0.2), (1, 0.05, 0.07, 0.0)])
    # teleport: 5° in 1 hour (300 nm/h)
    await _insert(conn, 11, [(2, 20.05, 20.05, 12.0), (1, 25.05, 20.05, 12.0)])
    # long gap: AIS off for 20 h, straight line would cut across whatever lies between
    await _insert(conn, 12, [(30, 40.05, 10.05, 12.0), (10, 41.05, 11.05, 12.0)])
    # antimeridian crossing
    await _insert(conn, 13, [(2, 50.05, 179.95, 12.0), (1.5, 50.05, -179.95, 12.0)])
    g = await _grid(conn, LaneParams(cell_deg=0.1, min_vessels=1))
    assert g == {}


async def test_min_vessels_hides_sparse_cells(conn):
    await _insert(conn, 20, [(2, 5.05, 5.05, 12.0), (1, 5.15, 5.05, 12.0)])
    for m in (21, 22, 23):
        await _insert(conn, m, [(2, 7.05, 7.05, 12.0), (1, 7.15, 7.05, 12.0)])
    g = await _grid(conn, LaneParams(cell_deg=0.1, min_vessels=3))
    assert set(g) == {(70, 70), (71, 70)}
    assert all(v == 3 for v in g.values())


# --- cache / locking -------------------------------------------------------------


async def test_same_window_shares_one_scan_and_windows_do_not_block_each_other(monkeypatch):
    import asyncio

    from app.services import traffic_lanes as tl

    monkeypatch.setattr(tl, "_cache", {})
    monkeypatch.setattr(tl, "_locks", {})
    release_30d = asyncio.Event()
    calls: list[int] = []

    async def fake_compute(db, p):
        calls.append(p.days)
        if p.days == 30:
            await release_30d.wait()  # a slow 30-day scan
        result = {"days": p.days}
        tl._cache[p] = (tl.time.monotonic(), result)
        return result

    monkeypatch.setattr(tl, "compute_traffic_lanes", fake_compute)

    slow = [asyncio.create_task(tl.get_traffic_lanes(None, LaneParams(days=30))) for _ in range(3)]
    await asyncio.sleep(0)
    # 7 days answers while the 30-day scan is still running
    assert await asyncio.wait_for(tl.get_traffic_lanes(None, LaneParams(days=7)), 1) == {"days": 7}
    release_30d.set()
    assert [r["days"] for r in await asyncio.gather(*slow)] == [30, 30, 30]
    assert sorted(calls) == [7, 30]  # three 30-day requests, one scan


async def test_endpoint_validates_tiles(monkeypatch):
    from fastapi import HTTPException

    from app.api import vessels as api
    from app.services import traffic_lanes as tl

    seen = []

    async def fake(db, p):
        seen.append(p)
        return {}

    monkeypatch.setattr(tl, "get_traffic_lanes", fake)
    base = {"days": 7, "cell_deg": None, "min_vessels": 3, "tile_size": 5, "db": None}
    await api.get_traffic_lanes_grid(**base, tile_lat=None, tile_lon=None)
    await api.get_traffic_lanes_grid(**base | {"tile_lat": 25, "tile_lon": -60})
    await api.get_traffic_lanes_grid(**base | {"tile_lat": 20, "tile_lon": -60, "tile_size": 20})
    await api.get_traffic_lanes_grid(**base | {"tile_lat": 25, "tile_lon": 56, "tile_size": 1})
    assert seen[0] == LaneParams(days=7)
    assert seen[1] == LaneParams(days=7, cell_deg=0.025, tile_lat=25, tile_lon=-60)
    assert seen[2] == LaneParams(days=7, cell_deg=0.1, tile_lat=20, tile_lon=-60, tile_size=20)
    assert seen[3] == LaneParams(days=7, cell_deg=0.005, tile_lat=25, tile_lon=56, tile_size=1)
    for kw in (
        {"tile_lat": 25, "tile_lon": None},  # half a tile
        {"tile_lat": 26, "tile_lon": 55},  # not on the tile grid
        {"tile_lat": 25, "tile_lon": 55, "tile_size": 20},  # not on the 20-degree grid
        {"tile_lat": 25, "tile_lon": 55, "tile_size": 3},  # no such level
        {"tile_lat": 20, "tile_lon": 40, "tile_size": 20, "cell_deg": 0.005},  # too fine for the tile
        {"cell_deg": 0.01, "tile_lat": None, "tile_lon": None},  # fine grid for the whole world
    ):
        args = base | {"tile_lat": None, "tile_lon": None} | kw
        with pytest.raises(HTTPException) as e:
            await api.get_traffic_lanes_grid(**args)
        assert e.value.status_code == 400


def test_cache_evicts_oldest_past_the_cell_budget(monkeypatch):
    from app.services import traffic_lanes as tl

    monkeypatch.setattr(tl, "_cache", {})
    monkeypatch.setattr(tl, "_locks", {})
    monkeypatch.setattr(tl, "MAX_CACHED_CELLS", 10)
    big = {"cells": [{}] * 6}
    a, b, c = (LaneParams(tile_lat=x, tile_lon=0) for x in (0, 5, 10))
    tl._store(a, big)
    tl._store(b, big)  # 12 cells > 10: the oldest (a) goes
    assert list(tl._cache) == [b]
    tl._store(c, {"cells": [{}] * 20})  # over budget on its own: kept, everything else goes
    assert list(tl._cache) == [c]
