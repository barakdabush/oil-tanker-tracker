"""Lightweight ONNX runtime serving for the offline-trained HAR-TFT + HAR-TCN oil forecaster.

Runs purely on NumPy + onnxruntime (no PyTorch or pandas required in the backend image).
Reads recent daily OHLCV bars from ``market_bars_daily``, builds the exact 37-channel feature
window matching ``ml/dataset.py``, averages predictions across all ONNX seeds in the bundle
stored in ``ml_model_artifacts`` (symbol='POOL', model_type='deep_quantile', horizon='multi'),
and maps vol-normalized outputs back into USD prices, % returns, bands, and probabilities.
"""

from __future__ import annotations

from bisect import bisect_right
import gzip
import logging
import math
import os
import pickle
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

import numpy as np
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.market_bars import MarketBarDaily
from app.models.ml_artifact import MLModelArtifact
from app.schemas.forecast import DeepHorizonForecast, DeepModelForecast
from app.services.heavy_reports import run_heavy

logger = logging.getLogger(__name__)

_LEVEL_SYMS = frozenset({"^VIX", "^OVX"})
_DIFF_SYMS = frozenset({"^TNX"})
_ENERGY_ASSETS = ("BZ=F", "CL=F", "RB=F", "HO=F", "NG=F")
_SPREAD_PAIRS = (
    ("spd_curve_z", "USO", "USL"),
    ("spd_curve_dbo_z", "USO", "DBO"),
    ("spd_brent_etf_z", "BNO", "USO"),
    ("spd_crack_rb_z", "RB=F", "CL=F"),
    ("spd_crack_ho_z", "HO=F", "CL=F"),
    ("spd_brent_wti_z", "BZ=F", "CL=F"),
    ("spd_ovx_vix_z", "^OVX", "^VIX"),
    ("spd_gold_oil_z", "GC=F", "BZ=F"),
)
_EWMA_LAMBDA = 0.94
_MIN_HISTORY = 30
_MEDIAN_IDX = 3  # QUANTILES = (0.05, 0.15, 0.25, 0.50, 0.75, 0.85, 0.95)
FELDMAN_PHYSICAL_EVENT_TYPES: tuple[str, ...] = (
    "chokepoint_attack_blockade",
    "opec_production_decision",
    "refinery_pipeline_outage",
    "inventory_macro_surprise",
)


# --------------------------------------------------------------------------- pure NumPy math


def _sc(arr: np.ndarray) -> np.ndarray:
    return np.clip(arr, -15.0, 15.0) / 2.0


def _pct_log_ret(c: np.ndarray) -> np.ndarray:
    out = np.full_like(c, np.nan, dtype=np.float64)
    if len(c) > 1:
        with np.errstate(divide="ignore", invalid="ignore"):
            out[1:] = 100.0 * np.log(c[1:] / c[:-1])
    return out


def _rolling_mean(arr: np.ndarray, win: int, min_periods: Optional[int] = None) -> np.ndarray:
    mp = win if min_periods is None else min_periods
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        w = arr[max(0, i - win + 1) : i + 1]
        v = w[np.isfinite(w)]
        if len(v) >= mp:
            out[i] = float(np.mean(v))
    return out


def _rolling_std(arr: np.ndarray, win: int, min_periods: Optional[int] = None) -> np.ndarray:
    mp = win if min_periods is None else min_periods
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        w = arr[max(0, i - win + 1) : i + 1]
        v = w[np.isfinite(w)]
        if len(v) >= mp and len(v) >= 2:
            out[i] = float(np.std(v, ddof=1))
    return out


def _causal_z(arr: np.ndarray, win: int = 60, min_periods: int = 20) -> np.ndarray:
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        if not np.isfinite(arr[i]):
            continue
        w = arr[max(0, i - win + 1) : i + 1]
        v = w[np.isfinite(w)]
        if len(v) >= min_periods:
            sd = float(np.std(v, ddof=1))
            if sd > 0.0:
                out[i] = np.clip((arr[i] - float(np.mean(v))) / sd, -5.0, 5.0)
    return out


def _ewma_sigma(log_ret: np.ndarray, lam: float = _EWMA_LAMBDA, min_periods: int = _MIN_HISTORY) -> np.ndarray:
    alpha = 1.0 - lam
    n = len(log_ret)
    out = np.full(n, np.nan, dtype=np.float64)
    var = np.nan
    count = 0
    for i in range(n):
        r = log_ret[i]
        if np.isfinite(r):
            r2 = r * r
            var = r2 if not np.isfinite(var) else (alpha * r2 + lam * var)
            count += 1
        if count >= min_periods and np.isfinite(var):
            out[i] = math.sqrt(var)
    return out


def _garman_klass_var(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        gk = 0.5 * np.log(h / l) ** 2 - (2.0 * math.log(2.0) - 1.0) * np.log(c / o) ** 2
    return np.maximum(gk, 1e-8)


def _reindex_to_dates(src_dates: list[date], src_vals: np.ndarray, target_dates: list[date]) -> np.ndarray:
    lut = dict(zip(src_dates, src_vals))
    return np.array([lut.get(d, np.nan) for d in target_dates], dtype=np.float64)


# --------------------------------------------------------------------------- feature window builder


def build_live_window(
    bars_by_symbol: dict[str, list[dict[str, Any]]],
    symbol: str,
    channels: list[str],
    lookback: int = 120,
    news_counts_by_date: Optional[dict[date, float]] = None,
) -> tuple[np.ndarray, np.ndarray, date, float, float]:
    """Build ``(x (1, L, C), m (1, L, C), as_of_date, last_close, last_sigma)`` for ``symbol``.

    ``bars_by_symbol[sym]`` is a list of dicts sorted ascending by ``bar_date`` with keys
    ``bar_date, open, high, low, close, volume``.
    """
    own = bars_by_symbol.get(symbol) or []
    if len(own) < max(lookback, _MIN_HISTORY + 25):
        raise ValueError(f"insufficient daily bars for {symbol}: {len(own)} < {max(lookback, _MIN_HISTORY + 25)}")

    dates = [b["bar_date"] for b in own]
    o = np.array([float(b["open"]) for b in own], dtype=np.float64)
    h = np.array([float(b["high"]) for b in own], dtype=np.float64)
    l = np.array([float(b["low"]) for b in own], dtype=np.float64)
    c = np.array([float(b["close"]) for b in own], dtype=np.float64)
    v = np.array([float(b["volume"]) if b.get("volume") is not None else np.nan for b in own], dtype=np.float64)

    n = len(own)
    log_ret = np.full(n, np.nan, dtype=np.float64)
    log_ret[1:] = np.log(c[1:] / c[:-1])
    sigma = _ewma_sigma(log_ret)
    gk = _garman_klass_var(o, h, l, c)
    with np.errstate(divide="ignore", invalid="ignore"):
        ls = np.log(sigma ** 2)
        har_1 = np.clip(np.log(gk) - ls, -5.0, 5.0)
        har_5 = np.clip(np.log(_rolling_mean(gk, 5)) - ls, -5.0, 5.0)
        har_22 = np.clip(np.log(_rolling_mean(gk, 22)) - ls, -5.0, 5.0)

    pc = np.concatenate([[np.nan], c[:-1]])
    with np.errstate(divide="ignore", invalid="ignore"):
        lv = np.where(v > 0.0, np.log1p(v), np.nan)
        cols: dict[str, np.ndarray] = {
            "own_har_1d": har_1,
            "own_har_5d": har_5,
            "own_har_22d": har_22,
            "own_ret": _sc(100.0 * np.log(c / pc)),
            "own_gap": _sc(100.0 * np.log(o / pc)),
            "own_intraday": _sc(100.0 * np.log(c / o)),
            "own_hi": _sc(100.0 * np.log(h / o)),
            "own_lo": _sc(100.0 * np.log(l / o)),
            "own_range": _sc(100.0 * np.log(h / l)),
            "own_vol_z": _causal_z(lv, 60, 20) / 2.0,
        }

    # Variance Risk Premium (OVX implied daily vol vs 22d realized vol)
    ovx_bars = bars_by_symbol.get("^OVX")
    if ovx_bars:
        ovx_d_dates = [b["bar_date"] for b in ovx_bars]
        ovx_c = np.array([float(b["close"]) for b in ovx_bars], dtype=np.float64)
        ovx_reidx = _reindex_to_dates(ovx_d_dates, ovx_c, dates)
        ovx_daily = (ovx_reidx / 100.0) / math.sqrt(252.0)
        rv_22d = np.sqrt(_rolling_mean(gk, 22))
        with np.errstate(divide="ignore", invalid="ignore"):
            vrp_raw = np.clip(
                np.log(np.maximum(ovx_daily, 1e-4)) - np.log(np.maximum(rv_22d, 1e-4)),
                -3.0,
                3.0,
            )
            vrp_raw = np.where(np.isfinite(ovx_daily) & np.isfinite(rv_22d), vrp_raw, np.nan)
        cols["own_vrp_log"] = vrp_raw / 2.0
        cols["own_vrp_z"] = _causal_z(vrp_raw, 60, 20) / 2.0

    # Cross-energy returns
    for sym in _ENERGY_ASSETS:
        sb = bars_by_symbol.get(sym)
        if sb:
            sd = [b["bar_date"] for b in sb]
            sc = np.array([float(b["close"]) for b in sb], dtype=np.float64)
            cols[f"en_{sym}_ret"] = _reindex_to_dates(sd, _sc(_pct_log_ret(sc)), dates)

    # Covariates
    for sym, sb in bars_by_symbol.items():
        if sym in _ENERGY_ASSETS or not sb:
            continue
        sd = [b["bar_date"] for b in sb]
        sc = np.array([float(b["close"]) for b in sb], dtype=np.float64)
        if sym in _LEVEL_SYMS:
            with np.errstate(divide="ignore", invalid="ignore"):
                cols[f"{sym}_lvl"] = _reindex_to_dates(sd, np.log(sc) - 3.0, dates)
            cols[f"{sym}_chg"] = _reindex_to_dates(sd, _sc(_pct_log_ret(sc)), dates)
            if sym == "^OVX":
                ovx_lr = np.full_like(sc, np.nan, dtype=np.float64)
                if len(sc) > 1:
                    with np.errstate(divide="ignore", invalid="ignore"):
                        ovx_lr[1:] = np.log(sc[1:] / sc[:-1])
                ovx_std = _rolling_std(ovx_lr, 22, 22)
                with np.errstate(divide="ignore", invalid="ignore"):
                    ovx_v = np.where(np.isfinite(ovx_std), np.log(np.maximum(ovx_std, 1e-4)), np.nan)
                cols["ovx_vol_22d"] = _reindex_to_dates(sd, np.clip(ovx_v + 3.0, -5.0, 5.0) / 2.0, dates)
                cols["ovx_vol_z"] = _reindex_to_dates(sd, _causal_z(ovx_v, 60, 20) / 2.0, dates)
        elif sym in _DIFF_SYMS:
            diff = np.full_like(sc, np.nan)
            if len(sc) > 1:
                diff[1:] = np.clip((sc[1:] - sc[:-1]) / 0.5, -5.0, 5.0)
            cols[f"{sym}_dchg"] = _reindex_to_dates(sd, diff, dates)
        else:
            cols[f"{sym}_ret"] = _reindex_to_dates(sd, _sc(_pct_log_ret(sc)), dates)

    # 5 Physical oil spreads
    for name, sa, sb_sym in _SPREAD_PAIRS:
        ba, bb = bars_by_symbol.get(sa), bars_by_symbol.get(sb_sym)
        if not ba or not bb:
            continue
        la = {b["bar_date"]: float(b["close"]) for b in ba}
        lb = {b["bar_date"]: float(b["close"]) for b in bb}
        common = sorted(set(la) & set(lb))
        if len(common) >= 30:
            ca = np.maximum(np.array([la[d] for d in common], dtype=np.float64), 1e-6)
            cb = np.maximum(np.array([lb[d] for d in common], dtype=np.float64), 1e-6)
            z = _causal_z(np.log(ca / cb), 60, 20) / 2.0
            cols[name] = _reindex_to_dates(common, z, dates)

    # Optional causal daily news-volume volatility channel (shifted by 1 trading day)
    if news_counts_by_date and "news_vol_z" in channels:
        raw_nv = np.array(
            [math.log1p(max(0.0, float(news_counts_by_date.get(d, 0.0)))) for d in dates],
            dtype=np.float64,
        )
        shifted_nv = np.concatenate([[np.nan], raw_nv[:-1]])
        cols["news_vol_z"] = _causal_z(shifted_nv, 60, 20) / 2.0

    # Optional stationary, zero-lookahead Feldman (2013) continuation-vs-reversal channels
    if news_counts_by_date and ("feldman_ret_phys" in channels or "feldman_ret_nophys" in channels):
        raw_phys = np.zeros(n, dtype=np.float64)
        first_pos = n
        for nd, cnt in news_counts_by_date.items():
            c_val = float(cnt)
            if not math.isfinite(c_val) or c_val <= 0.0:
                continue
            pos = bisect_right(dates, nd)
            if pos < n:
                raw_phys[pos] += c_val
                if pos < first_pos:
                    first_pos = pos
        shock = np.full(n, np.nan, dtype=np.float64)
        for i in range(first_pos + 20, n):
            q65 = float(np.quantile(raw_phys[max(first_pos, i - 60) : i], 0.65))
            shock[i] = 1.0 if raw_phys[i] > q65 else 0.0
        cols["feldman_ret_phys"] = cols["own_ret"] * shock
        cols["feldman_ret_nophys"] = cols["own_ret"] * (1.0 - shock)

    # Calendar channels
    dow = np.array([d.weekday() for d in dates], dtype=np.float64)
    mon = np.array([d.month for d in dates], dtype=np.float64)
    cols["cal_dow_sin"] = np.sin(2.0 * math.pi * dow / 5.0)
    cols["cal_dow_cos"] = np.cos(2.0 * math.pi * dow / 5.0)
    cols["cal_mon_sin"] = np.sin(2.0 * math.pi * mon / 12.0)
    cols["cal_mon_cos"] = np.cos(2.0 * math.pi * mon / 12.0)

    # Assemble last `lookback` rows in exact bundle channel order
    C = len(channels)
    X = np.zeros((lookback, C), dtype=np.float32)
    M = np.zeros((lookback, C), dtype=np.float32)
    sl = slice(n - lookback, n)
    for ci, ch in enumerate(channels):
        arr = cols.get(ch)
        if arr is None:
            continue
        sub = arr[sl]
        fin = np.isfinite(sub)
        X[fin, ci] = sub[fin].astype(np.float32)
        M[fin, ci] = 1.0

    last_sigma = float(sigma[-1])
    if not np.isfinite(last_sigma) or last_sigma <= 0.0:
        raise ValueError(f"invalid EWMA sigma for {symbol}: {last_sigma}")
    return X[None, :, :], M[None, :, :], dates[-1], float(c[-1]), last_sigma


# --------------------------------------------------------------------------- ONNX bundle cache & inference


class _LoadedBundle:
    def __init__(self, key: str, sessions: list[Any], meta: dict[str, Any]):
        self.key = key
        self.sessions = sessions
        self.meta = meta


_BUNDLE_CACHE: Optional[_LoadedBundle] = None


def load_bundle_bytes(raw_bytes: bytes, cache_key: str = "mem") -> _LoadedBundle:
    import onnxruntime as ort

    payload = pickle.loads(gzip.decompress(raw_bytes))
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    sessions = [
        ort.InferenceSession(blob, sess_options=opts, providers=["CPUExecutionProvider"])
        for blob in payload["onnx"]
    ]
    return _LoadedBundle(cache_key, sessions, payload["meta"])


def predict_deep_model_from_bars(
    bars_by_symbol: dict[str, list[dict[str, Any]]],
    symbol: str,
    bundle: _LoadedBundle,
    spot_override: Optional[float] = None,
    news_counts_by_date: Optional[dict[date, float]] = None,
) -> DeepModelForecast:
    meta = bundle.meta
    assets = list(meta["assets"])
    if symbol not in assets:
        raise ValueError(f"symbol {symbol} not in bundle assets {assets}")
    asset_idx = assets.index(symbol)
    channels = list(meta["channels"])
    horizons = [int(h) for h in meta["horizons"]]
    lookback = int(meta["lookback"])

    x, m, as_of_date, last_close, sigma = build_live_window(
        bars_by_symbol, symbol, channels, lookback, news_counts_by_date=news_counts_by_date
    )
    anchor_px = float(spot_override) if (spot_override is not None and spot_override > 0) else last_close
    a = np.array([asset_idx], dtype=np.int64)

    qs, rvs, tbs = [], [], []
    feed = {"x": x, "m": m, "asset": a}
    for sess in bundle.sessions:
        q, rv, tb = sess.run(None, feed)
        qs.append(q[0])
        rvs.append(rv[0])
        tbs.append(tb[0])

    q_ens = np.mean(qs, axis=0)      # (H, Q)
    rv_ens = np.mean(rvs, axis=0)    # (H,)
    tb_ens = np.mean(tbs, axis=0)    # (H, 3): [down, range, up]

    # Apply split-conformal per-horizon band scaling around the median when present in bundle meta
    raw_scales = meta.get("band_scales")
    if isinstance(raw_scales, (list, tuple)) and len(raw_scales) == len(horizons):
        scales = np.clip(np.asarray(raw_scales, dtype=np.float64), 0.5, 3.0)
        med = q_ens[:, _MEDIAN_IDX : _MEDIAN_IDX + 1]
        q_ens = med + (q_ens - med) * scales[:, None]

    out_horizons: dict[str, DeepHorizonForecast] = {}
    for j, h in enumerate(horizons):
        scale = sigma * math.sqrt(h)
        q_log = q_ens[j] * scale
        med_log = float(q_log[_MEDIAN_IDX])
        p05_log, p15_log, p85_log, p95_log = float(q_log[0]), float(q_log[1]), float(q_log[5]), float(q_log[6])

        ret_pct = (math.exp(med_log) - 1.0) * 100.0
        b70_lo_pct = (math.exp(p15_log) - 1.0) * 100.0
        b70_hi_pct = (math.exp(p85_log) - 1.0) * 100.0
        pred_px = anchor_px * math.exp(med_log)
        b70_lo_px = anchor_px * math.exp(p15_log)
        b70_hi_px = anchor_px * math.exp(p85_log)
        b90_lo_px = anchor_px * math.exp(p05_log)
        b90_hi_px = anchor_px * math.exp(p95_log)

        # Predicted horizon volatility (%) from RV head: exp(0.5 * lrv) * sigma * sqrt(h)
        exp_vol_pct = math.exp(0.5 * max(-3.0, min(3.0, float(rv_ens[j])))) * scale * 100.0

        # Conviction from |vol-normalized median|: ~top-20% threshold is |z| >= 0.12
        abs_z = abs(float(q_ens[j, _MEDIAN_IDX]))
        if abs_z >= 0.12:
            conviction = "High"
        elif abs_z >= 0.05:
            conviction = "Medium"
        else:
            conviction = "Low"

        # Low-conviction regimes have no directional edge — emit neutral rather than noisy calls
        if conviction == "Low":
            direction = "neutral"
        elif med_log > 0:
            direction = "bullish"
        else:
            direction = "bearish"

        p_down, p_range, p_up = float(tb_ens[j, 0]), float(tb_ens[j, 1]), float(tb_ens[j, 2])
        s_tb = max(p_down + p_range + p_up, 1e-9)
        out_horizons[f"{h}d"] = DeepHorizonForecast(
            horizon=f"{h}d",
            days=h,
            direction=direction,
            conviction=conviction,
            predicted_return_pct=round(ret_pct, 2),
            predicted_price_usd=round(pred_px, 2),
            band70_low_usd=round(b70_lo_px, 2),
            band70_high_usd=round(b70_hi_px, 2),
            band90_low_usd=round(b90_lo_px, 2),
            band90_high_usd=round(b90_hi_px, 2),
            band70_low_pct=round(b70_lo_pct, 2),
            band70_high_pct=round(b70_hi_pct, 2),
            expected_vol_pct=round(exp_vol_pct, 2),
            prob_up_pct=round(100.0 * p_up / s_tb, 1),
            prob_range_pct=round(100.0 * p_range / s_tb, 1),
            prob_down_pct=round(100.0 * p_down / s_tb, 1),
        )

    metrics = meta.get("metrics") or {}
    h5 = metrics.get("h5") or {}
    h10 = metrics.get("h10") or {}
    summary = {
        "h5_crps": round(float(h5["crps"]), 4) if "crps" in h5 else None,
        "h5_cov70": round(float(h5["coverage70"]), 3) if "coverage70" in h5 else None,
        "h10_rank_ic": round(float(h10["rank_ic"]), 3) if "rank_ic" in h10 else None,
        "h10_hit_top20": round(float(h10["hit_rate_top20_conviction"]), 3) if "hit_rate_top20_conviction" in h10 else None,
    }

    return DeepModelForecast(
        symbol=symbol,
        as_of_date=as_of_date,
        current_price_usd=round(anchor_px, 2),
        daily_vol_pct=round(sigma * 100.0, 2),
        n_models=len(bundle.sessions),
        data_cutoff=meta.get("data_cutoff"),
        horizons=out_horizons,
        backtest_summary={k: v for k, v in summary.items() if v is not None},
    )


# --------------------------------------------------------------------------- DB integration


async def _load_cached_bundle(db: AsyncSession) -> Optional[_LoadedBundle]:
    global _BUNDLE_CACHE

    stmt = select(MLModelArtifact).where(
        MLModelArtifact.symbol == "POOL",
        MLModelArtifact.model_type == "deep_quantile",
        MLModelArtifact.horizon == "multi",
    )
    art = (await db.execute(stmt)).scalar_one_or_none()
    if art is not None and art.model_blob:
        key = f"db:{art.trained_at.isoformat() if art.trained_at else '0'}:{len(art.model_blob)}"
        if _BUNDLE_CACHE is not None and _BUNDLE_CACHE.key == key:
            return _BUNDLE_CACHE
        bundle = await run_heavy(load_bundle_bytes, bytes(art.model_blob), cache_key=key)
        logger.info("loaded deep_quantile ONNX bundle from DB (%d models)", len(bundle.sessions))
        _BUNDLE_CACHE = bundle
        return bundle

    local_path = os.environ.get("DEEP_MODEL_BUNDLE_PATH")
    if local_path and Path(local_path).is_file():
        p = Path(local_path)
        key = f"file:{p}:{p.stat().st_mtime_ns}"
        if _BUNDLE_CACHE is not None and _BUNDLE_CACHE.key == key:
            return _BUNDLE_CACHE
        bundle = await run_heavy(load_bundle_bytes, p.read_bytes(), cache_key=key)
        logger.info("loaded deep_quantile ONNX bundle from %s (%d models)", p, len(bundle.sessions))
        _BUNDLE_CACHE = bundle
        return bundle

    return None


async def store_deep_model_bundle(db: AsyncSession, raw_bytes: bytes) -> dict[str, Any]:
    """Validate and upsert a gzipped ONNX ensemble bundle into ``ml_model_artifacts``."""
    global _BUNDLE_CACHE
    loaded = await run_heavy(load_bundle_bytes, raw_bytes, cache_key="upload")
    meta = loaded.meta
    cutoff_str = meta.get("data_cutoff")
    cutoff_date = date.fromisoformat(cutoff_str) if isinstance(cutoff_str, str) and len(cutoff_str) >= 10 else None
    metrics_json = {k: v for k, v in meta.items() if k != "channels"}

    stmt = pg_insert(MLModelArtifact).values(
        symbol="POOL",
        model_type="deep_quantile",
        horizon="multi",
        data_cutoff_date=cutoff_date,
        train_samples=int(meta.get("train_samples") or 0),
        metrics_json=metrics_json,
        model_blob=raw_bytes,
    ).on_conflict_do_update(
        constraint="uq_ml_model_artifact_key",
        set_={
            "data_cutoff_date": cutoff_date,
            "metrics_json": metrics_json,
            "model_blob": raw_bytes,
        },
    )
    await db.execute(stmt)
    await db.commit()
    _BUNDLE_CACHE = None  # force reload on next request
    return {"status": "ok", "n_models": len(loaded.sessions), "data_cutoff": cutoff_str, "bytes": len(raw_bytes)}


async def get_deep_model_forecast(
    db: AsyncSession,
    symbol: str,
    spot_override: Optional[float] = None,
) -> Optional[DeepModelForecast]:
    """Compute the side-by-side HAR-TFT + HAR-TCN forecast for ``symbol``, or None if unavailable."""
    try:
        bundle = await _load_cached_bundle(db)
        if bundle is None:
            return None
        since = date.today() - timedelta(days=420)
        stmt = (
            select(MarketBarDaily)
            .where(MarketBarDaily.bar_date >= since)
            .order_by(MarketBarDaily.symbol, MarketBarDaily.bar_date)
        )
        rows = (await db.execute(stmt)).scalars().all()
        if not rows:
            return None
        bars_by_sym: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            bars_by_sym.setdefault(r.symbol, []).append({
                "bar_date": r.bar_date,
                "open": r.open,
                "high": r.high,
                "low": r.low,
                "close": r.close,
                "volume": r.volume,
            })
        news_counts: Optional[dict[date, float]] = None
        ch_set = set(bundle.meta.get("channels") or ())
        wants_feldman = "feldman_ret_phys" in ch_set or "feldman_ret_nophys" in ch_set
        if wants_feldman or "news_vol_z" in ch_set:
            from sqlalchemy import cast, Date, func
            from app.models.news import NewsEvent

            nv_q = (
                select(cast(NewsEvent.first_seen_at, Date).label("d"), func.count(NewsEvent.id))
                .where(NewsEvent.first_seen_at >= since)
            )
            if wants_feldman:
                nv_q = nv_q.where(NewsEvent.event_type.in_(FELDMAN_PHYSICAL_EVENT_TYPES))
            nv_rows = (await db.execute(nv_q.group_by("d"))).all()
            news_counts = {r[0]: float(r[1]) for r in nv_rows if r[0] is not None}

        return await run_heavy(
            predict_deep_model_from_bars,
            bars_by_sym, symbol, bundle, spot_override=spot_override, news_counts_by_date=news_counts
        )
    except Exception as exc:
        logger.warning("deep_oil_forecaster failed for %s: %s", symbol, exc)
        return None
