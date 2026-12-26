"""Unit tests for oil flow pulse helpers, laden barrel estimation, and transit cargo snapshotting."""

from types import SimpleNamespace

import pytest

from app.api.analytics import _classify_flow_status
from app.services.chokepoint_monitor import _resolve_transit_cargo
from app.utils.cargo import LADEN_BARRELS_PER_DWT, estimate_laden_barrels_from_dwt


def test_estimate_laden_barrels_from_dwt_and_fallback():
    # Explicit DWT (VLCC ~300k DWT -> ~1.98M bbl)
    assert estimate_laden_barrels_from_dwt(300_000) == round(300_000 * LADEN_BARRELS_PER_DWT, 0)
    # Dimension fallback when DWT missing
    est = estimate_laden_barrels_from_dwt(None, length_m=330.0, beam_m=60.0)
    assert est is not None and 1_500_000 <= est <= 2_500_000
    # Missing all inputs -> None
    assert estimate_laden_barrels_from_dwt(None) is None
    assert estimate_laden_barrels_from_dwt(0) is None


def test_resolve_transit_cargo_uses_entry_draft_and_computes_barrels():
    vlcc = SimpleNamespace(
        length=330.0,
        beam=60.0,
        dwt=300_000.0,
        min_draft=10.5,
        max_draft=20.5,
        own_empty_draft=10.5,
        own_full_draft=20.5,
        draft=11.0,
        cargo_status="ballast",
    )
    # Entry draft 19.5m overrides current ballast status -> laden
    status, bbl = _resolve_transit_cargo(draft_on_entry=19.5, vessel=vlcc)
    assert status == "laden"
    # 1 m above her full draft: 1 x 330 x 60 x 0.9 x 1.025 tonnes less than a full cargo
    assert bbl == pytest.approx(300_000.0 * 6.6 - 330 * 60 * 0.9 * 1.025 * 7.3137, rel=1e-3)

    # Entry draft 11.0m -> ballast + 0 barrels
    status_b, bbl_b = _resolve_transit_cargo(draft_on_entry=11.0, vessel=vlcc)
    assert status_b == "ballast"
    assert bbl_b == 0.0

    # No draft and unknown vessel -> unknown + None barrels
    unknown_v = SimpleNamespace(
        length=180.0, beam=32.0, dwt=48_000.0, min_draft=None, max_draft=None, draft=None, cargo_status="unknown"
    )
    status_u, bbl_u = _resolve_transit_cargo(draft_on_entry=None, vessel=unknown_v)
    assert status_u == "unknown"
    assert bbl_u is None


def test_classify_flow_status_thresholds():
    assert _classify_flow_status(-30.0, baseline_days=3) == "low_data"
    assert _classify_flow_status(None, baseline_days=20) == "low_data"
    assert _classify_flow_status(-28.0, baseline_days=14) == "disrupted"
    assert _classify_flow_status(-14.5, baseline_days=14) == "tightening"
    assert _classify_flow_status(2.3, baseline_days=14) == "normal"
    assert _classify_flow_status(18.0, baseline_days=14) == "elevated"
