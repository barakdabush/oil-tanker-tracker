"""Evaluation metrics and significance tests for quantile / volatility forecasts."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from ml.config import MEDIAN_IDX, QUANTILES

TAU = np.asarray(QUANTILES)


def pinball_per_row(pred_q: np.ndarray, y: np.ndarray) -> np.ndarray:
    """(N, H, Q), (N, H) -> (N, H) mean-over-quantile pinball loss."""
    diff = y[..., None] - pred_q
    return np.maximum(TAU * diff, (TAU - 1.0) * diff).mean(-1)


def horizon_metrics(pred_q: np.ndarray, y: np.ndarray, rv_pred: np.ndarray, rv_true: np.ndarray,
                    horizons: Sequence[int], conviction_top: float = 0.2) -> dict:
    """Per-horizon pinball, CRPS(~2x pinball), 70% coverage, hit rates, rank IC, QLIKE."""
    out: dict = {}
    pb = pinball_per_row(pred_q, y)
    for j, h in enumerate(horizons):
        q50 = pred_q[:, j, MEDIAN_IDX]
        spread = np.maximum(pred_q[:, j, 5] - pred_q[:, j, 1], 1e-6)
        conv = np.abs(q50) / spread
        top = conv >= np.quantile(conv, 1.0 - conviction_top)
        hit = np.sign(q50) == np.sign(y[:, j])
        ic = spearmanr(q50, y[:, j]).statistic if np.std(q50) > 0 else float("nan")
        a, p = np.exp(rv_true[:, j]), np.exp(np.clip(rv_pred[:, j], -8, 8))
        qlike = float(np.mean(a / p - np.log(a / p) - 1.0)) if rv_pred is not None else float("nan")
        out[f"h{h}"] = {
            "pinball": float(pb[:, j].mean()),
            "crps": float(2.0 * pb[:, j].mean()),
            "coverage70": float(np.mean((y[:, j] >= pred_q[:, j, 1]) & (y[:, j] <= pred_q[:, j, 5]))),
            "hit_rate": float(hit.mean()),
            "hit_rate_top20_conviction": float(hit[top].mean()),
            "rank_ic": float(ic),
            "qlike": qlike,
            "n": int(len(y)),
        }
    return out


def dm_test(loss_a: np.ndarray, loss_b: np.ndarray, h: int) -> tuple[float, float]:
    """Diebold-Mariano on per-date loss series. Returns (stat, two-sided p). stat > 0 => B better than A.

    Uses a Newey-West long-run variance with ``h-1`` lags (overlapping h-day forecasts).
    """
    d = np.asarray(loss_a) - np.asarray(loss_b)
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 30:
        return float("nan"), float("nan")
    mu = d.mean()
    dc = d - mu
    lrv = float(np.dot(dc, dc) / n)
    for k in range(1, max(1, h)):
        w = 1.0 - k / h
        lrv += 2.0 * w * float(np.dot(dc[k:], dc[:-k]) / n)
    if lrv <= 0:
        return float("nan"), float("nan")
    stat = mu / math.sqrt(lrv / n)
    p = math.erfc(abs(stat) / math.sqrt(2.0))
    return float(stat), float(p)


def per_date_loss(pred_q: np.ndarray, y: np.ndarray, dates: np.ndarray, j: int) -> pd.Series:
    """Mean pinball per date (averaged across assets) for horizon index ``j`` - input to DM tests."""
    pb = pinball_per_row(pred_q, y)[:, j]
    return pd.Series(pb).groupby(dates).mean().sort_index()


def fit_band_scale(pred_q: np.ndarray, y: np.ndarray, lo_idx: int = 1, hi_idx: int = 5, target: float = 0.70) -> np.ndarray:
    """Per-horizon scale s so that median + s*(q-median) covers `target` in the 15-85% band on held-out data
    (split-conformal style recalibration). pred_q: (N,H,Q), y: (N,H). Returns (H,) scales."""
    med = pred_q[:, :, MEDIAN_IDX]
    scales = np.ones(pred_q.shape[1])
    for j in range(pred_q.shape[1]):
        lo, hi = pred_q[:, j, lo_idx] - med[:, j], pred_q[:, j, hi_idx] - med[:, j]
        d = y[:, j] - med[:, j]
        half = np.where(d >= 0, np.maximum(hi, 1e-9), np.maximum(-lo, 1e-9))
        ratio = np.abs(d) / half
        scales[j] = float(np.quantile(ratio, target))
    return np.clip(scales, 0.5, 3.0)


def apply_band_scale(pred_q: np.ndarray, scales: np.ndarray) -> np.ndarray:
    med = pred_q[:, :, MEDIAN_IDX : MEDIAN_IDX + 1]
    return med + (pred_q - med) * scales[None, :, None]
