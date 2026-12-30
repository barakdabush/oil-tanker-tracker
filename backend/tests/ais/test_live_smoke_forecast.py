"""The check of the live site after a deploy: the chance of a big move works, the removed forecasts stay away."""

import pytest

from scripts import live_prod_smoke
from scripts.live_prod_smoke import SmokeFailure

OUTLOOK = {
    "latest": {"target_date": "2026-12-30", "headline_model": "stage2", "probabilities_pct": {"climatology": 20.0, "stage2": 31.5}},
    "backtest": {"n": 500},
}


@pytest.mark.parametrize("outlook", [OUTLOOK, {**OUTLOOK, "latest": None}])
def test_a_working_outlook_passes(monkeypatch, outlook):
    monkeypatch.setattr(live_prod_smoke, "fetch_json", lambda *_, **__: (200, outlook))
    live_prod_smoke.check_spike_outlook("http://x", 10, 1)


@pytest.mark.parametrize("broken", [
    {}, {"latest": OUTLOOK["latest"]},
    {**OUTLOOK, "latest": {**OUTLOOK["latest"], "probabilities_pct": {"stage2": 31.5}}},
    {**OUTLOOK, "latest": {**OUTLOOK["latest"], "headline_model": "stage9"}},
])
def test_a_chance_without_its_normal_rate_or_headline_fails(monkeypatch, broken):
    monkeypatch.setattr(live_prod_smoke, "fetch_json", lambda *_, **__: (200, broken))
    with pytest.raises(SmokeFailure):
        live_prod_smoke.check_spike_outlook("http://x", 10, 1)


@pytest.mark.parametrize("status, passes", [(404, True), (500, False), (200, False)])
def test_only_not_found_proves_that_a_forecast_is_gone(monkeypatch, status, passes):
    def fetch(url, **_):
        if status == 200:
            return 200, {}
        raise SmokeFailure(f"HTTP {status} from {url}: ")

    monkeypatch.setattr(live_prod_smoke, "fetch_json", fetch)
    if passes:
        live_prod_smoke.check_removed_forecasts("http://x", 10, 1)
    else:
        with pytest.raises(SmokeFailure):
            live_prod_smoke.check_removed_forecasts("http://x", 10, 1)
