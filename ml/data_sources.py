"""Data loading for the offline ML package (Yahoo Finance or the production Postgres).

This module has no dependency on the backend ``app`` package so it can run on any training box.
"""

from __future__ import annotations

import argparse
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np
import pandas as pd

from ml.config import ASSETS, COVARIATES, RELEASE_LAG_DAYS

logger = logging.getLogger(__name__)

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
CACHE_DIR = Path(__file__).resolve().parent / "data"


def parse_yahoo_ohlcv(payload: dict[str, Any]) -> pd.DataFrame:
    """Yahoo chart payload -> date-indexed OHLCV frame (invalid bars dropped, OHLC repaired)."""
    res = (payload.get("chart") or {}).get("result") or []
    if not res:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    chart = res[0]
    ts = chart.get("timestamp") or []
    q = ((chart.get("indicators") or {}).get("quote") or [{}])[0]
    df = pd.DataFrame(
        {
            "open": q.get("open"),
            "high": q.get("high"),
            "low": q.get("low"),
            "close": q.get("close"),
            "volume": q.get("volume"),
        },
        index=pd.to_datetime(ts, unit="s", utc=True).tz_convert("UTC").tz_localize(None).normalize()
        if ts
        else pd.DatetimeIndex([]),
    ).astype(float)
    df = df[df["close"].notna() & (df["close"] > 0)]
    df["open"] = df["open"].where(df["open"] > 0, df["close"])
    df["high"] = df["high"].where(df["high"] > 0, df[["open", "close"]].max(axis=1))
    df["low"] = df["low"].where(df["low"] > 0, df[["open", "close"]].min(axis=1))
    df["high"] = df[["high", "open", "close", "low"]].max(axis=1)
    df["low"] = df[["low", "open", "close", "high"]].min(axis=1)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index.name = "date"
    return df


def yahoo_params(range_str: str) -> dict:
    """Query params for a daily Yahoo chart request.

    ``range=max`` with ``interval=1d`` silently degrades to MONTHLY bars, so 'max' is expressed
    as an explicit period1/period2 window starting 2006-01-01 (full daily history).
    """
    if range_str == "max":
        return {"period1": 1136073600, "period2": int(time.time()) + 86400, "interval": "1d"}
    return {"range": range_str, "interval": "1d"}


def download_bars(
    symbols: tuple[str, ...] = ASSETS + COVARIATES,
    range_str: str = "max",
    cache: bool = True,
    max_age_hours: float = 12.0,
) -> dict[str, pd.DataFrame]:
    """Download (or load cached) daily bars for ``symbols`` from Yahoo Finance."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, pd.DataFrame] = {}
    with httpx.Client(timeout=40.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for sym in symbols:
            path = CACHE_DIR / f"bars_{sym.replace('^', 'IDX_').replace('=', '_')}_{range_str}.parquet"
            if cache and path.exists() and (time.time() - path.stat().st_mtime) < max_age_hours * 3600:
                out[sym] = pd.read_parquet(path)
                continue
            r = client.get(YAHOO_URL.format(symbol=sym), params=yahoo_params(range_str))
            r.raise_for_status()
            df = parse_yahoo_ohlcv(r.json())
            if cache and len(df):
                df.to_parquet(path)
            out[sym] = df
            logger.info("downloaded %s: %d bars (%s -> %s)", sym, len(df),
                        df.index.min().date() if len(df) else None, df.index.max().date() if len(df) else None)
    return out


# ----------------------------------------------------------------------------- Postgres


def load_bars_from_db(dsn: str) -> dict[str, pd.DataFrame]:
    """Read ``market_bars_daily`` from the production DB (read-only)."""
    import psycopg2

    with psycopg2.connect(dsn) as conn:
        df = pd.read_sql(
            "SELECT symbol, bar_date, open, high, low, close, volume FROM market_bars_daily ORDER BY symbol, bar_date",
            conn,
        )
    df["bar_date"] = pd.to_datetime(df["bar_date"])
    return {
        s: g.set_index("bar_date").drop(columns="symbol").rename_axis("date")
        for s, g in df.groupby("symbol")
    }


def _shift_to_release(df: pd.DataFrame, date_col: str, lag_days: int) -> pd.DataFrame:
    """Re-index a frame by the date its values became PUBLIC (as-of date + release lag)."""
    out = df.copy()
    out["avail"] = pd.to_datetime(out[date_col]) + pd.Timedelta(days=lag_days)
    return out.drop(columns=date_col).set_index("avail").sort_index()


def load_extras_from_db(dsn: str) -> dict[str, pd.DataFrame]:
    """Weekly fundamentals (EIA/CFTC) and PortWatch chokepoint counts, shifted to release dates.

    NOTE: ``oil_fundamentals_weekly.report_date`` is the as-of date, not the publication date.
    """
    import psycopg2

    extras: dict[str, pd.DataFrame] = {}
    with psycopg2.connect(dsn) as conn:
        fw = pd.read_sql("SELECT * FROM oil_fundamentals_weekly ORDER BY report_date", conn)
        pw = pd.read_sql(
            "SELECT date, portname, n_tanker, capacity_tanker FROM portwatch_chokepoint_daily ORDER BY date", conn
        )
    if len(fw):
        cftc_cols = ["cftc_mm_long", "cftc_mm_short", "cftc_mm_net", "cftc_open_interest"]
        eia_cols = [
            "eia_crude_stocks_kbbl", "eia_cushing_stocks_kbbl", "eia_spr_stocks_kbbl", "eia_refinery_util_pct",
        ]
        extras["cftc"] = _shift_to_release(fw[["report_date"] + cftc_cols], "report_date", RELEASE_LAG_DAYS["cftc"])
        extras["eia"] = _shift_to_release(fw[["report_date"] + eia_cols], "report_date", RELEASE_LAG_DAYS["eia"])
    if len(pw):
        pw["key"] = pw["portname"].str.lower().map(_chokepoint_key)
        pw = pw.dropna(subset=["key"])
        wide = pw.pivot_table(index="date", columns="key", values="n_tanker", aggfunc="sum").add_prefix("pw_")
        wide.index = pd.to_datetime(wide.index) + pd.Timedelta(days=RELEASE_LAG_DAYS["portwatch"])
        extras["portwatch"] = wide.sort_index()
    return extras


def _chokepoint_key(name: str) -> Optional[str]:
    for key, needle in (("hormuz", "hormuz"), ("bab", "mandeb"), ("suez", "suez"), ("cape", "good hope"),
                        ("malacca", "malacca"), ("panama", "panama")):
        if needle in name:
            return key
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--range", default="max")
    args = ap.parse_args()
    bars = download_bars(range_str=args.range, cache=True, max_age_hours=0)
    print({k: len(v) for k, v in bars.items()})
