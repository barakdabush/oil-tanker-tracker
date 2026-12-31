"""Daily OHLCV bar fetcher, for the chance of a big oil price move and the Brent price in the analytics.

Pulls full Open/High/Low/Close/Volume history (up to ~20y, ``range=max``) from Yahoo Finance
for the energy complex plus cross-market covariates, and upserts into ``market_bars_daily``.
The pre-existing ``oil_prices`` / ``oil_macro_daily`` writers are intentionally untouched.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import date, datetime, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models.market_bars import MarketBarDaily
from app.utils.price_day import price_day

logger = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
RUN_INTERVAL_SECONDS = 6 * 60 * 60

# The energy complex, and series that move with it.
ENERGY_ASSET_SYMBOLS: tuple[str, ...] = ("BZ=F", "CL=F", "RB=F", "HO=F", "NG=F")
COVARIATE_SYMBOLS: tuple[str, ...] = (
    "DX-Y.NYB", "^VIX", "^OVX", "FRO", "STNG", "XLE", "HG=F", "FXI", "^TNX",
    "USO", "USL", "DBO", "BNO", "GC=F", "CAD=X", "NOK=X", "HYG", "VLO",
)
ALL_BAR_SYMBOLS: tuple[str, ...] = ENERGY_ASSET_SYMBOLS + COVARIATE_SYMBOLS


def _finite(x: Any) -> Optional[float]:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def parse_yahoo_ohlcv(symbol: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse a Yahoo chart payload into ``market_bars_daily`` row dicts (pure, unit-testable).

    Bars without a valid close, and quotes that belong to no trading day (``price_day``), are dropped. Inconsistent OHLC (high < low, or open/close
    outside [low, high]) is repaired by clamping so range-based estimators never see NaN/negatives.
    Duplicate dates keep the last bar.
    """
    result_list = (payload.get("chart") or {}).get("result") or []
    if not result_list:
        return []
    chart = result_list[0]
    timestamps = chart.get("timestamp") or []
    quote = ((chart.get("indicators") or {}).get("quote") or [{}])[0]
    opens, highs = quote.get("open") or [], quote.get("high") or []
    lows, closes = quote.get("low") or [], quote.get("close") or []
    vols = quote.get("volume") or []

    def at(arr: list, i: int) -> Optional[float]:
        return _finite(arr[i]) if i < len(arr) else None

    by_date: dict[date, dict[str, Any]] = {}
    for i, ts in enumerate(timestamps):
        c = at(closes, i)
        if ts is None or c is None or c <= 0:
            continue
        o, h, l, v = at(opens, i), at(highs, i), at(lows, i), at(vols, i)
        o = o if (o is not None and o > 0) else c
        h = h if (h is not None and h > 0) else max(o, c)
        l = l if (l is not None and l > 0) else min(o, c)
        h = max(h, o, c, l)
        l = min(l, o, c, h)
        d = price_day(symbol, ts, chart)
        if d is None:
            continue
        by_date[d] = {
            "symbol": symbol,
            "bar_date": d,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v if (v is not None and v >= 0) else None,
        }
    return [by_date[d] for d in sorted(by_date)]


class MarketBarsFetcher:
    """Backfills (``range=max``) then incrementally refreshes daily OHLCV bars."""

    async def run_periodic(self) -> None:
        await asyncio.sleep(75)
        while True:
            try:
                await self.fetch_and_store()
            except asyncio.CancelledError:
                break
            except Exception as e:  # noqa: BLE001
                logger.error(f"MarketBarsFetcher error: {type(e).__name__}: {e}")
                await asyncio.sleep(10 * 60)
                continue
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def _fetch_symbol(self, client: httpx.AsyncClient, symbol: str, range_str: str) -> list[dict[str, Any]]:
        if range_str == "max":
            # range=max + interval=1d silently degrades to MONTHLY bars; use an explicit window instead.
            params: dict[str, Any] = {
                "period1": 1136073600,  # 2006-01-01
                "period2": int(datetime.now(timezone.utc).timestamp()) + 86400,
                "interval": "1d",
            }
        else:
            params = {"range": range_str, "interval": "1d"}
        resp = await client.get(
            YAHOO_CHART_URL.format(symbol=symbol),
            params=params,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()
        return parse_yahoo_ohlcv(symbol, resp.json())

    async def fetch_and_store(
        self,
        range_str: Optional[str] = None,
        symbols: tuple[str, ...] = ALL_BAR_SYMBOLS,
    ) -> dict[str, Any]:
        """Fetch and upsert bars. Defaults per-symbol to ``max`` when <200 rows exist, else ``1mo``."""
        per_sym_range: dict[str, str] = {}
        if range_str is None:
            async with async_session() as session:
                rows_cnt = (
                    await session.execute(
                        select(MarketBarDaily.symbol, func.count())
                        .where(MarketBarDaily.symbol.in_(symbols))
                        .group_by(MarketBarDaily.symbol)
                    )
                ).all()
                counts = {sym: int(cnt) for sym, cnt in rows_cnt}
            for s in symbols:
                per_sym_range[s] = "max" if counts.get(s, 0) < 200 else "1mo"
        else:
            for s in symbols:
                per_sym_range[s] = range_str

        per_symbol: dict[str, int] = {}
        async with httpx.AsyncClient(timeout=40.0) as client:
            results = await asyncio.gather(
                *[self._fetch_symbol(client, s, per_sym_range[s]) for s in symbols],
                return_exceptions=True,
            )

        now = datetime.now(timezone.utc)
        async with async_session() as session:
            for sym, res in zip(symbols, results):
                if isinstance(res, Exception):
                    logger.warning(f"MarketBarsFetcher failed for {sym}: {type(res).__name__}: {res}")
                    per_symbol[sym] = 0
                    continue
                rows = [{**r, "fetched_at": now} for r in res]
                for i in range(0, len(rows), 500):
                    chunk = rows[i : i + 500]
                    stmt = pg_insert(MarketBarDaily).values(chunk)
                    await session.execute(
                        stmt.on_conflict_do_update(
                            index_elements=["symbol", "bar_date"],
                            set_={
                                "open": stmt.excluded.open,
                                "high": stmt.excluded.high,
                                "low": stmt.excluded.low,
                                "close": stmt.excluded.close,
                                "volume": stmt.excluded.volume,
                                "fetched_at": stmt.excluded.fetched_at,
                            },
                        )
                    )
                per_symbol[sym] = len(rows)
            await session.commit()

        total = sum(per_symbol.values())
        logger.info(f"MarketBarsFetcher: upserted {total} bars (range={range_str}) across {len(symbols)} symbols.")
        return {"range": range_str, "rows_upserted": total, "per_symbol": per_symbol}
