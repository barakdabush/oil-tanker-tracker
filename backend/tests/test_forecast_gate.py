from datetime import datetime, timedelta, timezone

from app.schemas.forecast import BottomLineForecastResponse, HorizonForecast
from app.services.forecast_gate import GateThresholds, apply_forecast_gate, evaluate_gate, gate_all

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
TH = GateThresholds("5d", 30, 0.0, 0.05, 55.0, 82.0, 45, False)


def row(feature="combined", **kw):
    base = dict(symbol="BZ=F", feature=feature, horizon="5d", n=100, mae_skill_vs_rw_pct=2.0,
                dm_p_value=0.01, band_coverage_pct=68.0, hit_rate_pct=55.0, spearman_ic=0.1)
    return {**base, **kw}


def report(*rows, age_days=1):
    return {"generated_at": (NOW - timedelta(days=age_days)).isoformat(), "rows": list(rows)}


def test_passes_when_all_limits_cleared():
    g = evaluate_gate(report(row()), "BZ=F", "combined", TH, NOW)
    assert g.status == "passed" and g.show and not g.reasons


def test_fails_on_negative_skill_high_p_and_bad_coverage():
    g = evaluate_gate(report(row(mae_skill_vs_rw_pct=-3.0, dm_p_value=0.4, band_coverage_pct=40.0)), "BZ=F", "combined", TH, NOW)
    assert g.status == "failed" and not g.show and len(g.reasons) == 3


def test_skill_exactly_at_limit_fails():
    assert not evaluate_gate(report(row(mae_skill_vs_rw_pct=0.0)), "BZ=F", "combined", TH, NOW).show


def test_missing_dm_p_fails():
    assert evaluate_gate(report(row(dm_p_value=None)), "BZ=F", "combined", TH, NOW).status == "failed"


def test_missing_coverage_does_not_fail():
    assert evaluate_gate(report(row(band_coverage_pct=None)), "BZ=F", "combined", TH, NOW).status == "passed"


def test_unvalidated_cases_shown_by_default_hidden_when_strict():
    strict = GateThresholds("5d", 30, 0.0, 0.05, 55.0, 82.0, 45, True)
    cases = [None, report(row(), age_days=90), report(row(n=5)), report(row(symbol="CL=F"))]
    for rep in cases:
        assert evaluate_gate(rep, "BZ=F", "combined", TH, NOW).status == "unvalidated"
        assert evaluate_gate(rep, "BZ=F", "combined", TH, NOW).show
        assert not evaluate_gate(rep, "BZ=F", "combined", strict, NOW).show


def _resp():
    h = HorizonForecast.model_construct(horizon="5d")
    return BottomLineForecastResponse.model_construct(
        symbol="BZ=F", symbol_label="Brent", daily_vol_pct=2.0, composite_score=10.0, verdict="Bullish",
        direction="bullish", headline_summary="x", horizons={"5d": h}, pillars=[], top_drivers=[],
        deep_model=None, forecast_withheld=False, withheld_reason=None, model_gates={},
    )


def test_apply_gate_withholds_failed_and_does_not_mutate_cached_response():
    resp = _resp()
    gates = gate_all("BZ=F", report(row(mae_skill_vs_rw_pct=-1.0), row("deep_ensemble")), TH)
    out = apply_forecast_gate(resp, None, gates)
    assert out.forecast_withheld and out.horizons == {} and out.verdict == "Withheld"
    assert "skill" in out.withheld_reason.lower()
    assert resp.horizons and not resp.forecast_withheld


def test_apply_gate_drops_failed_deep_model_keeps_passing_headline():
    resp = _resp()
    gates = gate_all("BZ=F", report(row(), row("deep_ensemble", dm_p_value=0.9)), TH)
    out = apply_forecast_gate(resp, "DEEP", gates)
    assert out.deep_model is None and not out.forecast_withheld and out.horizons


def test_default_settings_hide_unvalidated_models():
    th = GateThresholds.from_settings()
    assert th.hide_unvalidated is True
    g = evaluate_gate(None, "BZ=F", "combined", th, NOW)
    assert g.status == "unvalidated" and not g.show
