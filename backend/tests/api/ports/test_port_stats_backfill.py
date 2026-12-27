from datetime import date

from app.services.data_coverage import classify_coverage
from app.services.port_stats_backfill import (
    ZoneIndex,
    aggregate_port_counts,
    classify_position,
    presence_start,
)

H = 3600.0


def test_coverage_blind_when_no_positions():
    assert classify_coverage(0, 0, 0, 3000)[:2] == ("blind", "no_positions")


def test_coverage_blind_on_few_active_hours():
    assert classify_coverage(500, 100, 3, 3000)[:2] == ("blind", "ais_outage")


def test_coverage_partial_for_gappy_day_and_small_footprint():
    assert classify_coverage(50000, 3000, 14, 3000)[:2] == ("partial", "gaps_in_day")
    status, reason, ratio = classify_coverage(6000, 700, 24, 3400)
    assert (status, reason) == ("partial", "reduced_footprint") and ratio < 0.5


def test_coverage_ok():
    assert classify_coverage(80000, 3300, 24, 3400)[0] == "ok"
    assert classify_coverage(80000, 3300, 24, None)[0] == "ok"  # no baseline -> cannot judge footprint


def test_presence_start_walks_back_through_contiguous_run():
    s = [(0, None), (10 * H, 5), (12 * H, 5), (14 * H, 5)]
    assert presence_start(s, 5) == 10 * H


def test_presence_start_breaks_on_gap_and_other_port():
    assert presence_start([(0, 5), (10 * H, 5), (12 * H, 5)], 5) == 10 * H  # 10h gap > 6h
    assert presence_start([(0, 7), (2 * H, 5), (4 * H, 5)], 5) == 2 * H
    assert presence_start([(0, 5), (2 * H, None)], 5) is None


def test_aggregate_matches_live_rules():
    out = aggregate_port_counts({1: {"berthed": [3.0, 5.0], "anchored": [2.0, 4.0, 200.0]}, 2: {"berthed": [1.0], "anchored": []}})
    assert out[1]["berthed_count"] == 2 and out[1]["anchored_waiting_count"] == 3
    assert out[1]["avg_wait_hours"] == 68.67
    assert out[1]["median_wait_hours"] == 3.0  # >=168h waits ignored when active ones exist
    assert out[2]["avg_wait_hours"] is None and out[2]["median_wait_hours"] is None


def test_classify_position_radius_port():
    z = ZoneIndex(radius_ports=[(1, 25.12, 56.36)])
    assert classify_position(z, 25.12, 56.36, 0.0, 5) == ("at_port", 1)  # moored at the port point
    assert classify_position(z, 25.25, 56.36, 0.2, 1)[0] == "anchored_waiting"  # ~14 km, slow
    assert classify_position(z, 26.5, 56.36, 12.0, 0)[0].startswith("in_transit")


# ── API: /ports/trends + /ports/coverage ─────────────────────────────────────
from datetime import date as _date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.ports import get_data_coverage, get_ports_trends


class _R:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def scalars(self):
        return self


def _cov(d, status, reason=None, src="live"):
    return SimpleNamespace(
        stat_date=_date.fromisoformat(d), status=status, reason=reason, positions_count=10,
        distinct_vessels=5, active_hours=24, baseline_vessels=3000, vessel_ratio=0.9,
        port_stats_ports=3, port_stats_source=src,
    )


@pytest.mark.asyncio
async def test_trends_returns_series_with_source_and_coverage():
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        _R([(1, _date(2026, 12, 5), 2.0, 3.0, 4.0, 3.0, "replay")]),
        _R([]),  # No ships now
        _R([1]),  # but one was heard nearby, so the port is empty
        _R([(1, _date(2026, 12, 5), 2.0, 3.0)]),
        _R([(1, "Fujairah", "UAE", "Gulf")]),
        _R([_cov("2026-12-01", "ok", None, "backfill"), _cov("2026-11-30", "blind", "no_positions", "none")]),
    ]))
    out = await get_ports_trends(days=30, port_ids=None, db=db)
    assert out["series"][0]["data_source"] == "backfill" and out["series"][0]["total_count"] == 5
    assert out["ports"] == [{"port_id": 1, "name": "Fujairah", "country": "UAE", "region": "Gulf"}]
    assert out["series"][1]["total_count"] == 0  # Now
    assert [c["status"] for c in out["coverage"]] == ["ok", "blind"]
    assert out["coverage"][1]["reason"] == "no_positions"


@pytest.mark.asyncio
async def test_coverage_endpoint_counts_and_filters():
    rows = [_cov("2026-06-01", "blind", "no_positions", "none"), _cov("2026-06-02", "blind", "no_positions", "none"), _cov("2026-06-03", "ok")]
    db = SimpleNamespace(execute=AsyncMock(return_value=_R(rows)))
    out = await get_data_coverage(days=400, status=None, db=db)
    assert out["counts"] == {"blind": 2, "ok": 1}
    db2 = SimpleNamespace(execute=AsyncMock(return_value=_R(rows)))
    assert len((await get_data_coverage(days=400, status="blind", db=db2))["coverage"]) == 2
