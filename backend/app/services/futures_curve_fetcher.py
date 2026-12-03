"""Live NYMEX WTI (CL) and ICE Brent (BZ) forward futures curve fetcher (M1 -> M12).

Uses Yahoo Finance individual CME/NYM contract tickers (e.g. CLF27.NYM, BZM27.NYM)
with an in-memory 15-minute TTL cache so live backwardation/contango structure
renders instantly in the UI without rate-limiting Yahoo.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

_MONTH_CODES = "FGHJKMNQUVXZ"  # Jan..Dec
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
_CACHE_TTL_SEC = 900.0
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOCKS: dict[str, asyncio.Lock] = {}


def build_contract_schedule(symbol: str, today: Optional[date] = None) -> list[dict[str, Any]]:
    """Build forward contract tickers for M1, M2, M3, M6, M9, M12 from ``today``.

    ICE Brent (BZ) expires on the last business day two months prior to delivery,
    whereas NYMEX WTI (CL) expires ~20th of the prior month.
    """
    d = today or date.today()
    is_brent = symbol.upper().startswith("BZ")
    root = "BZ" if is_brent else "CL"
    if is_brent:
        base_offset = 2 if d.day < 26 else 3
    else:
        base_offset = 1 if d.day < 18 else 2
    offsets = (0, 1, 2, 5, 8, 11)
    out: list[dict[str, Any]] = []
    for rel in offsets:
        m_total = (d.year * 12 + (d.month - 1)) + base_offset + rel
        yr, mo0 = divmod(m_total, 12)
        code = _MONTH_CODES[mo0]
        ticker = f"{root}{code}{yr % 100:02d}.NYM"
        out.append({
            "contract": ticker,
            "label": f"{_MONTH_NAMES[mo0]} '{yr % 100:02d}",
            "months_out": rel + 1,
        })
    return out


def classify_curve_structure(m1_m12_pct: float) -> str:
    """Classify backwardation vs contango from (M12 - M1) / M1 * 100."""
    if m1_m12_pct <= -5.0:
        return "Steep Backwardation"
    if m1_m12_pct <= -1.2:
        return "Backwardation"
    if m1_m12_pct >= 5.0:
        return "Steep Contango"
    if m1_m12_pct >= 1.2:
        return "Contango"
    return "Flat"


async def _fetch_contract_price(client: httpx.AsyncClient, ticker: str) -> Optional[float]:
    try:
        r = await client.get(_YAHOO_CHART.format(ticker=ticker), params={"range": "5d", "interval": "1d"})
        if r.status_code != 200:
            return None
        res = (r.json().get("chart", {}).get("result") or [None])[0]
        if not res:
            return None
        meta = res.get("meta") or {}
        mkt_time = meta.get("regularMarketTime")
        if mkt_time is not None and (time.time() - float(mkt_time)) > 5 * 86400:
            return None  # expired or stale contract
        px = meta.get("regularMarketPrice")
        if px is not None and float(px) > 0:
            return round(float(px), 2)
        closes = ((res.get("indicators", {}).get("quote") or [{}])[0]).get("close") or []
        valid = [float(c) for c in closes if c is not None and float(c) > 0]
        return round(valid[-1], 2) if valid else None
    except Exception:
        return None


async def fetch_futures_curve(symbol: str = "BZ=F") -> dict[str, Any]:
    """Return cached live M1..M12 forward curve & backwardation/contango summary."""
    sym = "BZ=F" if symbol.upper().startswith("BZ") else "CL=F"
    now = time.monotonic()
    hit = _CACHE.get(sym)
    if hit and (now - hit[0]) < _CACHE_TTL_SEC:
        return hit[1]

    lock = _LOCKS.setdefault(sym, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        hit = _CACHE.get(sym)
        if hit and (now - hit[0]) < _CACHE_TTL_SEC:
            return hit[1]

        schedule = build_contract_schedule(sym)
        async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
            prices = await asyncio.gather(*[_fetch_contract_price(client, item["contract"]) for item in schedule])

        points = []
        for item, px in zip(schedule, prices):
            if px is not None:
                points.append({**item, "price_usd": px})

        if len(points) < 2:
            return {
                "symbol": sym,
                "as_of_date": date.today().isoformat(),
                "structure": "Unavailable",
                "m1_price_usd": points[0]["price_usd"] if points else None,
                "m6_price_usd": None,
                "m12_price_usd": None,
                "m1_m6_spread_usd": None,
                "m1_m6_spread_pct": None,
                "m1_m12_spread_usd": None,
                "m1_m12_spread_pct": None,
                "points": points,
            }

        m1 = points[0]["price_usd"]
        m6_candidates = [p for p in points if p["months_out"] >= 4]
        m6_pt = min(m6_candidates, key=lambda p: abs(p["months_out"] - 6)) if m6_candidates else None
        m12_pt = points[-1]
        m6 = m6_pt["price_usd"] if m6_pt else None
        m12 = m12_pt["price_usd"]

        sp6_usd = round(m6 - m1, 2) if m6 is not None else None
        sp6_pct = round(((m6 - m1) / m1) * 100.0, 2) if m6 is not None else None
        sp12_usd = round(m12 - m1, 2)
        sp12_pct = round(((m12 - m1) / m1) * 100.0, 2)

        result = {
            "symbol": sym,
            "as_of_date": date.today().isoformat(),
            "structure": classify_curve_structure(sp12_pct),
            "m1_price_usd": m1,
            "m6_price_usd": m6,
            "m12_price_usd": m12,
            "m1_m6_spread_usd": sp6_usd,
            "m1_m6_spread_pct": sp6_pct,
            "m1_m12_spread_usd": sp12_usd,
            "m1_m12_spread_pct": sp12_pct,
            "points": points,
        }
        _CACHE[sym] = (now, result)
        return result
