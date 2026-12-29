"""Daily logger and realized-outcome scorer for the Deep Ensemble oil forecaster.

Periodically:
1. Logs live predictions for BZ=F & CL=F (1d/3d/5d/7d/10d) into ``deep_forecast_snapshots``.
2. On first run, seeds strictly post-cutoff out-of-sample snapshots (as_of_date > data_cutoff)
   using only bars <= as_of_date so customers immediately see a genuine live track record.
3. Auto-scores every unscored snapshot once ``days`` trading sessions have elapsed.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.deep_forecast_snapshot import DeepForecastSnapshot
from app.models.market_bars import MarketBarDaily
from app.services.deep_oil_forecaster import _load_cached_bundle, predict_deep_model_from_bars
from app.services.heavy_reports import run_heavy

logger = logging.getLogger(__name__)

TRACKED_SYMBOLS = ("BZ=F", "CL=F")
RUN_INTERVAL_SECONDS = 6 * 3600
_RECORD_LOCK = asyncio.Lock()


def _score_snapshot(snap: DeepForecastSnapshot, target_date: date, actual_price: float) -> None:
    """Populate realized return, direction hit, 70%/90% band coverage, and abs error."""
    spot = float(snap.spot_price_usd)
    if spot <= 0 or actual_price <= 0:
        return
    actual_ret_pct = ((actual_price / spot) - 1.0) * 100.0
    snap.target_date = target_date
    snap.actual_price_usd = round(actual_price, 2)
    snap.actual_return_pct = round(actual_ret_pct, 2)
    if snap.direction == "neutral":
        snap.hit_direction = None
    else:
        snap.hit_direction = (snap.direction == "bullish" and actual_ret_pct > 0) or (
            snap.direction == "bearish" and actual_ret_pct < 0
        )
    snap.in_band70 = bool(snap.band70_low_usd <= actual_price <= snap.band70_high_usd)
    snap.in_band90 = bool(snap.band90_low_usd <= actual_price <= snap.band90_high_usd)
    snap.abs_err_pct = round(abs(actual_ret_pct - float(snap.predicted_return_pct)), 2)
    snap.scored_at = datetime.now(timezone.utc)


async def _load_recent_bars(db: AsyncSession, lookback_days: int = 500) -> dict[str, list[dict[str, Any]]]:
    since = date.today() - timedelta(days=lookback_days)
    stmt = (
        select(MarketBarDaily)
        .where(MarketBarDaily.bar_date >= since)
        .order_by(MarketBarDaily.symbol, MarketBarDaily.bar_date)
    )
    rows = (await db.execute(stmt)).scalars().all()
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r.symbol, []).append({
            "bar_date": r.bar_date,
            "open": r.open,
            "high": r.high,
            "low": r.low,
            "close": r.close,
            "volume": r.volume,
        })
    return out


async def _upsert_forecast_snapshots(db: AsyncSession, fc) -> int:
    count = 0
    for h_key, h in fc.horizons.items():
        stmt = pg_insert(DeepForecastSnapshot).values(
            symbol=fc.symbol,
            as_of_date=fc.as_of_date,
            horizon=h_key,
            days=h.days,
            model_name=fc.model_name,
            data_cutoff=fc.data_cutoff,
            spot_price_usd=fc.current_price_usd,
            predicted_price_usd=h.predicted_price_usd,
            predicted_return_pct=h.predicted_return_pct,
            band70_low_usd=h.band70_low_usd,
            band70_high_usd=h.band70_high_usd,
            band90_low_usd=h.band90_low_usd,
            band90_high_usd=h.band90_high_usd,
            direction=h.direction,
            conviction=h.conviction,
            prob_up_pct=h.prob_up_pct,
            prob_down_pct=h.prob_down_pct,
        ).on_conflict_do_nothing(index_elements=["symbol", "as_of_date", "horizon"])
        await db.execute(stmt)
        count += 1
    return count


def _settled_bars(
    bars_by_sym: dict[str, list[dict[str, Any]]],
    today_utc: date,
) -> dict[str, list[dict[str, Any]]]:
    """Exclude incomplete intraday bars (bar_date >= today_utc) so snapshots only use settled closes."""
    return {
        sym: [b for b in bl if b["bar_date"] < today_utc]
        for sym, bl in bars_by_sym.items()
    }


async def record_and_score_snapshots(db: AsyncSession) -> dict[str, int]:
    """Record live (+ strictly post-cutoff) predictions and score all elapsed horizons."""
    async with _RECORD_LOCK:
        bundle = await _load_cached_bundle(db)
        if bundle is None:
            return {"recorded": 0, "scored": 0}

        today_utc = datetime.now(timezone.utc).date()
        bars_by_sym = _settled_bars(await _load_recent_bars(db), today_utc)
        if not bars_by_sym:
            return {"recorded": 0, "scored": 0}

        recorded = 0
        cutoff_str = bundle.meta.get("data_cutoff")
        cutoff_date = date.fromisoformat(cutoff_str) if isinstance(cutoff_str, str) and len(cutoff_str) >= 10 else None

        existing_n = (await db.execute(select(func.count()).select_from(DeepForecastSnapshot))).scalar() or 0

        for sym in TRACKED_SYMBOLS:
            own = bars_by_sym.get(sym) or []
            if len(own) < 160:
                continue
            # On first run, seed strictly post-cutoff dates (zero leakage) so scorecard populates immediately
            if existing_n < 20 and cutoff_date is not None:
                seed_dates = [b["bar_date"] for b in own if b["bar_date"] > cutoff_date][-25:]
            else:
                seed_dates = [own[-1]["bar_date"]]

            for d in seed_dates:
                trunc = {
                    s: [b for b in bl if b["bar_date"] <= d]
                    for s, bl in bars_by_sym.items()
                }
                try:
                    fc = await run_heavy(predict_deep_model_from_bars, trunc, sym, bundle)
                    recorded += await _upsert_forecast_snapshots(db, fc)
                except Exception as exc:
                    logger.debug("skip snapshot %s %s: %s", sym, d, exc)

        # Score all unscored snapshots where `days` trading bars exist after `as_of_date`
        unscored = (
            await db.execute(
                select(DeepForecastSnapshot).where(DeepForecastSnapshot.scored_at.is_(None))
            )
        ).scalars().all()

        scored = 0
        for snap in unscored:
            own = bars_by_sym.get(snap.symbol) or []
            dates = [b["bar_date"] for b in own]
            try:
                idx = dates.index(snap.as_of_date)
            except ValueError:
                continue
            t_idx = idx + int(snap.days)
            if t_idx < len(own):
                _score_snapshot(snap, own[t_idx]["bar_date"], float(own[t_idx]["close"]))
                scored += 1

        await db.commit()
        return {"recorded": recorded, "scored": scored}


async def get_deep_scorecard(db: AsyncSession, symbol: str = "BZ=F", days: int = 90) -> dict[str, Any]:
    """Return live realized accuracy, 70%/90% band coverage, MAE, and recent scored rows."""
    since = date.today() - timedelta(days=days)
    stmt = (
        select(DeepForecastSnapshot)
        .where(
            DeepForecastSnapshot.symbol == symbol,
            DeepForecastSnapshot.as_of_date >= since,
        )
        .order_by(DeepForecastSnapshot.as_of_date.desc(), DeepForecastSnapshot.days.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    if not rows:
        # Lazy-populate on first API call if worker hasn't run yet
        await record_and_score_snapshots(db)
        rows = (await db.execute(stmt)).scalars().all()

    by_h: dict[str, list[DeepForecastSnapshot]] = {}
    for r in rows:
        if r.scored_at is not None:
            by_h.setdefault(r.horizon, []).append(r)

    horizons_summary: dict[str, dict[str, Any]] = {}
    for h_key in ("1d", "3d", "5d", "7d", "10d"):
        s_rows = by_h.get(h_key) or []
        if not s_rows:
            continue
        dir_rows = [r for r in s_rows if r.hit_direction is not None]
        hi_rows = [r for r in dir_rows if r.conviction == "High"]
        horizons_summary[h_key] = {
            "n_scored": len(s_rows),
            "band70_coverage_pct": round(100.0 * sum(1 for r in s_rows if r.in_band70) / len(s_rows), 1),
            "band90_coverage_pct": round(100.0 * sum(1 for r in s_rows if r.in_band90) / len(s_rows), 1),
            "direction_hit_pct": round(100.0 * sum(1 for r in dir_rows if r.hit_direction) / len(dir_rows), 1)
            if dir_rows else None,
            "high_conviction_hit_pct": round(100.0 * sum(1 for r in hi_rows if r.hit_direction) / len(hi_rows), 1)
            if hi_rows else None,
            "mae_pct": round(sum(float(r.abs_err_pct or 0.0) for r in s_rows) / len(s_rows), 2),
        }

    recent = [
        {
            "as_of_date": r.as_of_date.isoformat(),
            "target_date": r.target_date.isoformat() if r.target_date else None,
            "horizon": r.horizon,
            "spot_price_usd": r.spot_price_usd,
            "predicted_price_usd": r.predicted_price_usd,
            "predicted_return_pct": r.predicted_return_pct,
            "actual_price_usd": r.actual_price_usd,
            "actual_return_pct": r.actual_return_pct,
            "band70_low_usd": r.band70_low_usd,
            "band70_high_usd": r.band70_high_usd,
            "direction": r.direction,
            "conviction": r.conviction,
            "hit_direction": r.hit_direction,
            "in_band70": r.in_band70,
            "abs_err_pct": r.abs_err_pct,
        }
        for r in rows
        if r.scored_at is not None
    ][:20]

    total_scored = sum(v["n_scored"] for v in horizons_summary.values())
    total_pending = sum(1 for r in rows if r.scored_at is None)
    return {
        "symbol": symbol,
        "window_days": days,
        "total_scored": total_scored,
        "total_pending": total_pending,
        "horizons": horizons_summary,
        "recent": recent,
    }


class DeepForecastTracker:
    """Periodic worker task logging and scoring live deep-ensemble forecasts."""

    async def run_periodic(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                async with async_session() as db:
                    stats = await record_and_score_snapshots(db)
                    logger.info("DeepForecastTracker: %s", stats)
            except Exception as exc:
                logger.warning("DeepForecastTracker error: %s", exc)
            await asyncio.sleep(RUN_INTERVAL_SECONDS)
