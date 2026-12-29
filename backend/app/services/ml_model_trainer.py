"""Continuous Training (CT) background trainer & artifact loader for Oil ML Risk Models.

Trains the 6 ML risk models per symbol (12 total across Brent BZ=F and WTI CL=F):
- Big-Swing Volatility Regime Ensemble (HAR-OVX-ML): 3d, 5d, 7d
- Supply-Shock Upside Spike Radar: 3d, 5d, 7d

Persists gzip-compressed sklearn pipelines + verified out-of-sample goodness metrics
(accuracy, ROC-AUC, lift, precision, base rate, p-value, trained_at) to
``ml_model_artifacts`` so ``GET /api/forecast/bottom-line`` only runs fast (<10ms)
live inference instead of retraining on every HTTP request.
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import pickle
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.chokepoint import PortWatchChokepointDaily
from app.models.global_oil_features import (
    OilFundamentalsWeekly,
    OilMacroDaily,
    OilPrice,
)
from app.models.ml_artifact import MLModelArtifact
from app.services.gbt_oil_model import (
    run_har_volatility_ensemble,
    run_walkforward_spike_detector,
)
from app.services.heavy_reports import run_heavy
from app.services.news_predictor import build_news_analog_memory
from app.services.portwatch_fetcher import PRICE_MODEL_PORTIDS

logger = logging.getLogger(__name__)

TRAIN_SYMBOLS: tuple[str, ...] = ("BZ=F", "CL=F")
TRAIN_HORIZONS: tuple[tuple[str, int], ...] = (("3d", 3), ("5d", 5), ("7d", 7))

# In-memory cache of deserialized model artifacts: symbol -> (loaded_mono, dict[(model_type, horizon) -> payload])
_ARTIFACT_MEM_CACHE: dict[str, tuple[float, dict[tuple[str, str], dict[str, Any]]]] = {}
_ARTIFACT_MEM_TTL_SEC = 180.0


def serialize_model(model_obj: Any) -> bytes:
    """Serialize and gzip-compress a trained sklearn pipeline/tuple for DB storage."""
    return gzip.compress(pickle.dumps(model_obj, protocol=pickle.HIGHEST_PROTOCOL), compresslevel=6)


def deserialize_model(blob: bytes) -> Any:
    """Decompress and deserialize a persisted sklearn pipeline/tuple."""
    return pickle.loads(gzip.decompress(blob))


def clear_artifact_cache(symbol: Optional[str] = None) -> None:
    if symbol:
        _ARTIFACT_MEM_CACHE.pop(symbol, None)
    else:
        _ARTIFACT_MEM_CACHE.clear()


async def load_latest_artifacts(
    db: AsyncSession,
    symbol: str,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Return latest persisted ML artifacts for ``symbol`` keyed by ``(model_type, horizon)``.

    Each entry contains: ``model``, ``metrics``, ``trained_at``, ``data_cutoff_date``, ``train_samples``.
    Gracefully returns ``{}`` if the table is empty or not migrated yet.
    """
    now_mono = time.monotonic()
    cached = _ARTIFACT_MEM_CACHE.get(symbol)
    if cached and (now_mono - cached[0]) < _ARTIFACT_MEM_TTL_SEC:
        return cached[1]

    try:
        rows = list(
            (
                await db.execute(
                    select(MLModelArtifact).where(MLModelArtifact.symbol == symbol)
                )
            ).scalars().all()
        )
    except Exception as exc:
        logger.warning("Could not query ml_model_artifacts (table may not be migrated yet): %s", exc)
        return {}

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        try:
            model_obj = await run_heavy(deserialize_model, r.model_blob)
        except Exception as exc:
            logger.warning(
                "Failed to deserialize MLModelArtifact %s/%s/%s: %s",
                r.symbol, r.model_type, r.horizon, exc,
            )
            continue
        out[(r.model_type, r.horizon)] = {
            "model": model_obj,
            "metrics": dict(r.metrics_json or {}),
            "trained_at": r.trained_at,
            "data_cutoff_date": r.data_cutoff_date,
            "train_samples": r.train_samples,
        }

    _ARTIFACT_MEM_CACHE[symbol] = (now_mono, out)
    return out


async def _load_training_dataset(db: AsyncSession, symbol: str) -> tuple[list[dict[str, Any]], Optional[Any]]:
    """Assemble the 5-year daily feature matrix rows for offline training."""
    from app.services.oil_price_predictor import _assemble_gbt_daily_rows

    now = datetime.now(timezone.utc)
    cutoff_5y = (now - timedelta(days=1850)).date()

    price_rows = list(
        (
            await db.execute(
                select(OilPrice)
                .where(OilPrice.price_date >= cutoff_5y)
                .order_by(OilPrice.price_date.asc())
            )
        ).scalars().all()
    )
    macro_rows = list(
        (
            await db.execute(
                select(OilMacroDaily)
                .where(OilMacroDaily.date >= cutoff_5y)
                .order_by(OilMacroDaily.date.asc())
            )
        ).scalars().all()
    )
    fundamentals_rows = list(
        (
            await db.execute(
                select(OilFundamentalsWeekly)
                .where(OilFundamentalsWeekly.report_date >= cutoff_5y)
                .order_by(OilFundamentalsWeekly.report_date.asc())
            )
        ).scalars().all()
    )
    pw_rows = (
        await db.execute(
            select(
                PortWatchChokepointDaily.date,
                PortWatchChokepointDaily.portname,
                PortWatchChokepointDaily.n_tanker,
                PortWatchChokepointDaily.capacity_tanker,
            )
            .where(PortWatchChokepointDaily.date >= cutoff_5y, PortWatchChokepointDaily.portid.in_(PRICE_MODEL_PORTIDS))
            .order_by(PortWatchChokepointDaily.date.asc())
        )
    ).all()
    pw_by_date: dict[Any, dict[str, float]] = {}
    for dt_val, pname, n_t, cap_t in pw_rows:
        bucket = pw_by_date.setdefault(
            dt_val,
            {
                "pw_hormuz_tankers": 0.0,
                "pw_hormuz_capacity": 0.0,
                "pw_bab_tankers": 0.0,
                "pw_suez_tankers": 0.0,
                "pw_cape_tankers": 0.0,
                "pw_global_tankers": 0.0,
            },
        )
        nt_val = float(n_t or 0.0)
        cap_val = float(cap_t or 0.0)
        bucket["pw_global_tankers"] += nt_val
        p_low = (pname or "").lower()
        if "hormuz" in p_low:
            bucket["pw_hormuz_tankers"] += nt_val
            bucket["pw_hormuz_capacity"] += cap_val
        elif "mandeb" in p_low:
            bucket["pw_bab_tankers"] += nt_val
        elif "suez" in p_low:
            bucket["pw_suez_tankers"] += nt_val
        elif "good hope" in p_low or "cape" in p_low:
            bucket["pw_cape_tankers"] += nt_val

    memory = await build_news_analog_memory(db, symbol=symbol)
    macro_by_date = {m.date: m for m in macro_rows}
    daily_rows = _assemble_gbt_daily_rows(
        price_rows=price_rows,
        macro_by_date=macro_by_date,
        pw_by_date=pw_by_date,
        fundamentals_rows=fundamentals_rows,
        news_records=memory.records,
    )
    latest_dt = price_rows[-1].price_date if price_rows else None
    return daily_rows, latest_dt


async def _upsert_artifact(
    db: AsyncSession,
    symbol: str,
    model_type: str,
    horizon: str,
    data_cutoff_date: Any,
    train_samples: int,
    metrics: dict[str, Any],
    model_obj: Any,
) -> None:
    now_utc = datetime.now(timezone.utc)
    blob = serialize_model(model_obj)
    stmt = (
        pg_insert(MLModelArtifact)
        .values(
            symbol=symbol,
            model_type=model_type,
            horizon=horizon,
            trained_at=now_utc,
            data_cutoff_date=data_cutoff_date,
            train_samples=train_samples,
            metrics_json=metrics,
            model_blob=blob,
        )
        .on_conflict_do_update(
            constraint="uq_ml_model_artifact_key",
            set_={
                "trained_at": now_utc,
                "data_cutoff_date": data_cutoff_date,
                "train_samples": train_samples,
                "metrics_json": metrics,
                "model_blob": blob,
            },
        )
    )
    await db.execute(stmt)


async def train_all_models(
    db: AsyncSession,
    symbols: tuple[str, ...] = TRAIN_SYMBOLS,
) -> dict[str, Any]:
    """Train and persist all 6 ML risk models per symbol (with OOS safety gate)."""
    from app.services.forecast_reports import bottom_line_reports

    t0 = time.monotonic()
    saved = 0
    skipped = 0
    details: dict[str, dict[str, Any]] = defaultdict(dict)

    for sym in symbols:
        price_key = "brent_close_usd" if sym == "BZ=F" else "wti_close_usd"
        daily_rows, latest_dt = await _load_training_dataset(db, symbol=sym)
        if len(daily_rows) < 270:
            logger.warning("MLModelTrainer: insufficient daily rows (%d) for %s; skipping.", len(daily_rows), sym)
            skipped += len(TRAIN_HORIZONS) * 2
            continue

        for h_label, h_days in TRAIN_HORIZONS:
            # 1. HAR-OVX-ML Volatility Ensemble
            vol_res, vol_pair, vol_n = await run_heavy(
                run_har_volatility_ensemble,
                daily_rows,
                price_key,
                h_days,
                240,
                25,
                1000,
                True,
            )
            vol_auc = vol_res.get("roc_auc")
            if vol_pair is not None and (vol_auc is None or vol_auc >= 0.48):
                await _upsert_artifact(
                    db=db,
                    symbol=sym,
                    model_type="har_volatility",
                    horizon=h_label,
                    data_cutoff_date=latest_dt,
                    train_samples=vol_n,
                    metrics=vol_res,
                    model_obj=vol_pair,
                )
                saved += 1
                details[sym][f"har_volatility_{h_label}"] = {
                    "tier1_acc": vol_res.get("tier1_accuracy_pct"),
                    "auc": vol_auc,
                    "samples": vol_n,
                }
            else:
                skipped += 1
                logger.warning("MLModelTrainer: skipped %s har_volatility %s (auc=%s)", sym, h_label, vol_auc)

            # 2. Supply-Shock Spike Radar
            sp_res, sp_clf, sp_n = await run_heavy(
                run_walkforward_spike_detector,
                daily_rows,
                price_key,
                h_days,
                240,
                25,
                1000,
                True,
            )
            sp_auc = sp_res.get("roc_auc")
            if sp_clf is not None and (sp_auc is None or sp_auc >= 0.48):
                await _upsert_artifact(
                    db=db,
                    symbol=sym,
                    model_type="spike_radar",
                    horizon=h_label,
                    data_cutoff_date=latest_dt,
                    train_samples=sp_n,
                    metrics=sp_res,
                    model_obj=sp_clf,
                )
                saved += 1
                details[sym][f"spike_radar_{h_label}"] = {
                    "lift_x": sp_res.get("lift_x"),
                    "auc": sp_auc,
                    "samples": sp_n,
                }
            else:
                skipped += 1
                logger.warning("MLModelTrainer: skipped %s spike_radar %s (auc=%s)", sym, h_label, sp_auc)

        await db.commit()
        clear_artifact_cache(sym)
        bottom_line_reports.clear()

    elapsed = round(time.monotonic() - t0, 1)
    logger.info("MLModelTrainer: saved=%d skipped=%d in %.1fs", saved, skipped, elapsed)
    return {
        "saved": saved,
        "skipped": skipped,
        "elapsed_sec": elapsed,
        "models": dict(details),
    }


class MLModelTrainer:
    """Periodic Continuous Training worker running every 4 hours in worker.py."""

    def __init__(self, interval_hours: float = 4.0):
        self.interval_seconds = max(900.0, interval_hours * 3600.0)

    async def run_once(self) -> dict[str, Any]:
        async with async_session() as db:
            return await train_all_models(db)

    async def run_periodic(self) -> None:
        # Short initial delay so DB migrations & price fetchers finish first
        await asyncio.sleep(25)
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("MLModelTrainer periodic run failed: %s", exc)
            await asyncio.sleep(self.interval_seconds)
