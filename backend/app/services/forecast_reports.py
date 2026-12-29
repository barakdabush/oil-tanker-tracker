"""The shared, temporarily kept results behind the forecast pages (see ``heavy_reports``).

``load_gated_forecast`` is the only way a price forecast may reach a customer, on the site or through
the AI analyst: it drops a model that has not passed validation, and does not run it either.
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.schemas.forecast import BottomLineForecastResponse, DeepModelForecast, ForecastReplayResponse
from app.services.deep_oil_forecaster import get_deep_model_forecast
from app.services.forecast_gate import apply_forecast_gate, gate_all
from app.services.heavy_reports import SharedReports
from app.services.oil_price_predictor import build_bottom_line_forecast

bottom_line_reports: SharedReports[BottomLineForecastResponse] = SharedReports(ttl_seconds=600, max_entries=4)
deep_model_reports: SharedReports[DeepModelForecast] = SharedReports(ttl_seconds=600, max_entries=4)
replay_reports: SharedReports[ForecastReplayResponse] = SharedReports(ttl_seconds=300, max_entries=64)
# Its test period changes by one trading day per day
feature_importance_reports: SharedReports[dict[str, Any]] = SharedReports(ttl_seconds=3600, max_entries=16)
diagnostic_reports: SharedReports[dict[str, Any]] = SharedReports(ttl_seconds=600, max_entries=8)


async def load_gated_forecast(symbol: str) -> BottomLineForecastResponse:
    """The bottom-line forecast without the models that have not passed validation."""
    gates = gate_all(symbol)
    may_show = {model: gate.show or not settings.FORECAST_GATE_ENABLED for model, gate in gates.items()}
    with_horizons = may_show["four_pillar"]
    forecast = await bottom_line_reports.get(
        (symbol, with_horizons),  # One made without horizons must not be served once the gate opens
        lambda db: build_bottom_line_forecast(db, symbol=symbol, with_horizons=with_horizons),
    )
    deep_model = None
    if may_show["deep_ensemble"]:
        spot = forecast.current_price_usd
        deep_model = await deep_model_reports.get(
            (symbol, spot),
            lambda db: get_deep_model_forecast(db, symbol=symbol, spot_override=spot),
        )
    return apply_forecast_gate(forecast, deep_model, gates)
