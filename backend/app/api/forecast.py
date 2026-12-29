"""Unified Bottom-Line Oil Price Predictor REST API."""

import hmac
import os
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db
from app.schemas.forecast import BottomLineForecastResponse, ForecastReplayResponse
from app.services.forecast_gate import apply_forecast_gate
from app.services.forecast_reports import (
    bottom_line_reports,
    diagnostic_reports,
    feature_importance_reports,
    replay_reports,
)
from app.services.oil_price_predictor import (
    build_bottom_line_forecast,
    build_feature_importance_report,
    build_forecast_replay,
    build_model_benchmark_report,
)

router = APIRouter()


@router.get("/bottom-line", response_model=BottomLineForecastResponse)
async def get_bottom_line_forecast(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
    db: AsyncSession = Depends(get_db),
):
    """Return the unified Bottom-Line oil price forecast (3d, 5d, 7d) for Brent (BZ=F) or WTI (CL=F)."""
    resp = await bottom_line_reports.get(symbol, lambda own_db: build_bottom_line_forecast(own_db, symbol=symbol))
    from app.services.deep_oil_forecaster import get_deep_model_forecast

    deep_model = await get_deep_model_forecast(db, symbol=symbol, spot_override=resp.current_price_usd)
    return apply_forecast_gate(resp, deep_model)


@router.get("/replay", response_model=ForecastReplayResponse)
async def get_forecast_replay(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
    as_of_date: Optional[date] = Query(
        None,
        description="Optional past date (YYYY-MM-DD) to replay the forecast from without future leakage. Omit for Today (live).",
    ),
    window_days: int = Query(30, ge=14, le=90),
):
    """Return actual prices + per-feature & combined dashed forecast lines (+3d, +5d, +7d) as of today or any past date."""
    return await replay_reports.get(
        (symbol, as_of_date, window_days),
        lambda db: build_forecast_replay(db, symbol=symbol, as_of_date=as_of_date, window_days=window_days),
    )


@router.post("/retrain", dependencies=[Depends(require_debug_token)])
async def trigger_ml_retrain(
    db: AsyncSession = Depends(get_db),
):
    """Trigger immediate retraining & persistence of all 12 ML risk models (Brent + WTI x 3d/5d/7d)."""
    from app.services.ml_model_trainer import train_all_models

    return await train_all_models(db)


@router.get("/feature-importance")
async def get_feature_importance(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
    horizon: str = Query("5d", pattern="^(3d|5d|7d|14d)$"),
    include_all_candidates: bool = Query(True),
):
    """Return strictly out-of-sample permutation feature importance ranked by OOS accuracy lift."""
    return await feature_importance_reports.get(
        (symbol, horizon, include_all_candidates),
        lambda db: build_feature_importance_report(
            db, symbol=symbol, horizon=horizon, include_all_candidates=include_all_candidates
        ),
    )


@router.get("/model-benchmark", dependencies=[Depends(require_debug_token)])
async def get_model_benchmark():
    """Benchmark Expanding vs Rolling 300d vs Extreme-Only vs Big-Move Volatility Alert across Brent & WTI."""
    return await diagnostic_reports.get("model-benchmark", build_model_benchmark_report)


@router.get("/data-quality", dependencies=[Depends(require_debug_token)])
async def get_data_quality_audit():
    """Run full data quality, null-rate, outlier, join-alignment, and feature drift audit across all forecasting tables."""
    from app.services.data_quality_audit import run_data_quality_audit

    return await diagnostic_reports.get("data-quality", run_data_quality_audit)


@router.get("/spike-forensics", dependencies=[Depends(require_debug_token)])
async def get_spike_forensics(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
    top_n: int = Query(3, ge=1, le=10),
    horizon_days: int = Query(5, ge=1, le=14),
):
    """Find top N distinct historical oil price spikes and return all 7-day pre-spike news, physical ship, macro, and storage precursors."""
    from app.services.data_quality_audit import build_spike_forensics_report

    return await diagnostic_reports.get(
        ("spike-forensics", symbol, top_n, horizon_days),
        lambda db: build_spike_forensics_report(db, symbol=symbol, top_n=top_n, horizon_days=horizon_days),
    )


@router.post("/backfill-bars", dependencies=[Depends(require_debug_token)])
async def backfill_market_bars(
    range_str: str = Query("max", pattern="^(1mo|1y|5y|10y|max)$", alias="range"),
):
    """Backfill full daily OHLCV (up to ~20y) for the energy complex + covariates into market_bars_daily."""
    from app.services.market_bars_fetcher import MarketBarsFetcher

    return await MarketBarsFetcher().fetch_and_store(range_str=range_str)


@router.post("/backfill-macro", dependencies=[Depends(require_debug_token)])
async def backfill_macro_features(
    days: int = Query(1825, ge=30, le=3650, description="Days of macro, CFTC/EIA fundamentals, and IMF PortWatch data to backfill."),
    include_portwatch: bool = Query(False, description="Also backfill 5-year IMF PortWatch satellite-AIS chokepoint tanker counts."),
):
    """Backfill 5-year daily oil_prices, oil_macro_daily (crack/curve/demand/hurricane), weekly CFTC COT + EIA storage, and optional PortWatch."""
    from app.services.macro_market_fetcher import MacroMarketFetcher
    from app.services.oil_fundamentals_fetcher import OilFundamentalsFetcher
    from app.services.oil_price_fetcher import OilPriceFetcher
    from app.services.portwatch_fetcher import PortWatchFetcher

    await OilPriceFetcher().fetch_prices(days=days + 30)
    macro_stats = await MacroMarketFetcher().fetch_and_store(days=days)
    fundamentals_stats = await OilFundamentalsFetcher().fetch_and_store(days=days)
    portwatch_rows = 0
    if include_portwatch:
        portwatch_rows = await PortWatchFetcher().fetch_and_store(lookback_days=days)
    return {
        "macro": macro_stats,
        "fundamentals": fundamentals_stats,
        "portwatch_rows_upserted": portwatch_rows,
    }


@router.post("/upload-deep-model")
async def upload_deep_model_bundle(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Upload a gzipped ONNX ensemble bundle (deep_quantile_bundle.pkl.gz) into ml_model_artifacts.

    Requires Authorization: Bearer <ADMIN_DEBUG_TOKEN> or X-Debug-Token header.
    """
    expected = (os.environ.get("ADMIN_DEBUG_TOKEN") or "").strip()
    auth = (request.headers.get("authorization") or "").strip()
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (request.headers.get("x-debug-token") or "").strip()
    if not expected or not tok or not hmac.compare_digest(tok, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing debug token.")
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty bundle body.")
    from app.services.deep_oil_forecaster import store_deep_model_bundle

    return await store_deep_model_bundle(db, raw)


@router.get("/deep-scorecard")
async def get_deep_model_scorecard(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
    days: int = Query(90, ge=7, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Return live realized accuracy, 70%/90% band coverage, MAE, and recent scored predictions."""
    from app.services.deep_forecast_tracker import get_deep_scorecard

    return await get_deep_scorecard(db, symbol=symbol, days=days)


@router.get("/spike-outlook")
async def get_spike_outlook(db: AsyncSession = Depends(get_db)):
    """Chance of a big Brent move next session (base rate + adjustments), with backtest and live Brier scorecards."""
    from app.services.spike_forecaster import build_spike_outlook

    return await build_spike_outlook(db)


@router.get("/futures-curve")
async def get_live_futures_curve(
    symbol: str = Query("BZ=F", pattern="^(BZ=F|CL=F)$"),
):
    """Return live M1->M12 forward curve & backwardation/contango structure for Brent or WTI."""
    from app.services.futures_curve_fetcher import fetch_futures_curve

    return await fetch_futures_curve(symbol=symbol)


