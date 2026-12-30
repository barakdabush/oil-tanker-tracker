"""What we can say about the oil price ahead: the chance of a big next move, and the market's own futures prices.

A forecast belongs here only when it beat a simple guess in a test on past data (RULES.md 1.9).
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db

router = APIRouter()


@router.get("/data-quality", dependencies=[Depends(require_debug_token)])
async def get_data_quality_audit(db: AsyncSession = Depends(get_db)):
    """Check the stored market data: missing days, impossible values, jumps and values that stay the same too long."""
    from app.services.data_quality_audit import run_data_quality_audit

    return await run_data_quality_audit(db)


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
