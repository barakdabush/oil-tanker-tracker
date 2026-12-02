"""Multi-task labels: vol-normalized returns, forward realized vol, triple-barrier.

Every feature/sigma at index ``t`` uses data up to and including day ``t`` only; labels at ``t``
use days ``t+1 .. t+h``. Invalid labels are NaN (floats) or -1 (triple-barrier class).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd

from ml.config import BARRIER_K, EWMA_LAMBDA, HORIZONS, MIN_HISTORY


def log_returns(close: pd.Series) -> pd.Series:
    return np.log(close / close.shift(1))


def ewma_sigma(returns: pd.Series, lam: float = EWMA_LAMBDA, min_periods: int = MIN_HISTORY) -> pd.Series:
    """Causal RiskMetrics EWMA volatility (daily). ``sigma[t]`` includes ``returns[t]``."""
    var = (returns ** 2).ewm(alpha=1.0 - lam, adjust=False, min_periods=min_periods).mean()
    return np.sqrt(var)


def garman_klass_var(o: pd.Series, h: pd.Series, l: pd.Series, c: pd.Series) -> pd.Series:
    """Garman-Klass daily variance estimate from OHLC (>= 0, floored)."""
    gk = 0.5 * np.log(h / l) ** 2 - (2.0 * np.log(2.0) - 1.0) * np.log(c / o) ** 2
    return gk.clip(lower=1e-8)


def forward_mean(x: pd.Series, h: int) -> pd.Series:
    """Mean of ``x[t+1 .. t+h]`` (NaN where the window is incomplete)."""
    return x[::-1].rolling(h).mean()[::-1].shift(-1)


def triple_barrier(
    close: np.ndarray, high: np.ndarray, low: np.ndarray, sigma: np.ndarray, h: int, k: float = BARRIER_K
) -> np.ndarray:
    """First-touch class over days ``t+1..t+h``: 0=down first, 1=timeout, 2=up first, -1=invalid.

    Barriers are ``close[t] * exp(+/- k*sigma[t]*sqrt(h))`` checked against forward High/Low.
    If both barriers are touched within the same bar the order is unknowable -> timeout (1).
    """
    n = len(close)
    out = np.full(n, -1, dtype=np.int64)
    width = k * sigma * np.sqrt(h)
    upper = close * np.exp(width)
    lower = close * np.exp(-width)
    valid = np.isfinite(width) & (np.arange(n) + h < n)
    state = np.zeros(n, dtype=np.int64)  # 0 undecided, 1 up, 2 down, 3 ambiguous
    for step in range(1, h + 1):
        hi = np.full(n, np.nan)
        lo = np.full(n, np.nan)
        hi[: n - step] = high[step:]
        lo[: n - step] = low[step:]
        hit_up = hi >= upper
        hit_dn = lo <= lower
        undecided = state == 0
        state[undecided & hit_up & hit_dn] = 3
        state[undecided & hit_up & ~hit_dn] = 1
        state[undecided & hit_dn & ~hit_up] = 2
    cls = np.where(state == 1, 2, np.where(state == 2, 0, 1))
    out[valid] = cls[valid]
    return out


def make_labels(df: pd.DataFrame, horizons: Sequence[int] = HORIZONS) -> pd.DataFrame:
    """Build all labels for one asset. ``df`` needs columns open, high, low, close (date-indexed, sorted).

    Returns a frame with: ``sigma`` and, per horizon h: ``ret_z_h``, ``lrv_h``, ``tb_h``.
    ``lrv_h`` = log(forward mean GK variance / sigma_t^2) (stationary, high-SNR volatility target).
    """
    r = log_returns(df["close"])
    sigma = ewma_sigma(r)
    gk = garman_klass_var(df["open"], df["high"], df["low"], df["close"])
    logc = np.log(df["close"])
    out = pd.DataFrame(index=df.index)
    out["sigma"] = sigma
    c, hi, lo, sg = (df["close"].to_numpy(float), df["high"].to_numpy(float),
                     df["low"].to_numpy(float), sigma.to_numpy(float))
    for h in horizons:
        fwd = logc.shift(-h) - logc
        out[f"ret_z_{h}"] = fwd / (sigma * np.sqrt(h))
        fm = forward_mean(gk, h)
        out[f"lrv_{h}"] = np.log(fm) - np.log(sigma ** 2)
        out[f"tb_{h}"] = triple_barrier(c, hi, lo, sg, h)
    return out.replace([np.inf, -np.inf], np.nan)
