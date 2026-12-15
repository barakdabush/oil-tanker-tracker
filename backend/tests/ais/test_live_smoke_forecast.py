"""Live smoke check for /api/forecast/bottom-line accepts a gate-withheld forecast."""

import pytest

from scripts import live_prod_smoke

SHOWN = {"symbol": "BZ=F", "horizons": {"5d": {}}, "verdict": "Bullish", "current_price_usd": 80.0}
WITHHELD = {
    "symbol": "BZ=F", "horizons": {}, "verdict": "Withheld", "forecast_withheld": True,
    "withheld_reason": "Headline forecast withheld: No backtest report found",
    "model_gates": {"four_pillar": {"status": "unvalidated", "show": False}},
}


def _patch(monkeypatch, payload):
    monkeypatch.setattr(live_prod_smoke, "fetch_json", lambda url, timeout=20, retries=3: (200, payload))


def test_shown_forecast_passes(monkeypatch):
    _patch(monkeypatch, SHOWN)
    assert "verdict=Bullish" in live_prod_smoke.check_forecast_bottom_line("http://x", 10, 1)


def test_withheld_forecast_passes(monkeypatch):
    _patch(monkeypatch, WITHHELD)
    assert "withheld" in live_prod_smoke.check_forecast_bottom_line("http://x", 10, 1)


@pytest.mark.parametrize("broken", [
    {**WITHHELD, "withheld_reason": ""},
    {**WITHHELD, "model_gates": {}},
    {**WITHHELD, "horizons": {"5d": {}}},
    {**SHOWN, "horizons": {}},
])
def test_invalid_payloads_fail(monkeypatch, broken):
    _patch(monkeypatch, broken)
    with pytest.raises(live_prod_smoke.SmokeFailure):
        live_prod_smoke.check_forecast_bottom_line("http://x", 10, 1)
