"""Pure scoring helpers for backtesting point forecasts against a random-walk baseline.

No DB / IO. A "sample" is one (predicted_return_pct, actual_return_pct) pair for a single
anchor date and horizon. The random-walk baseline predicts a 0% return, so its absolute error
is simply ``|actual|``.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Optional, Sequence

import numpy as np

# Predictions smaller than this (in %) are treated as "no directional call".
NEUTRAL_BAND_PCT = 0.25
# Nominal coverage of a +/-1 sigma band under normality.
NOMINAL_ONE_SIGMA_COVERAGE_PCT = 68.3


@dataclass(frozen=True)
class Sample:
    predicted_return_pct: float
    actual_return_pct: float
    band_low_return_pct: Optional[float] = None
    band_high_return_pct: Optional[float] = None


@dataclass(frozen=True)
class ForecastScore:
    n: int
    mae_pct: Optional[float]
    rw_mae_pct: Optional[float]
    mae_skill_vs_rw_pct: Optional[float]  # >0 means better than random walk
    dm_stat: Optional[float]              # >0 means model beats random walk
    dm_p_value: Optional[float]           # two-sided
    directional_n: int
    hit_rate_pct: Optional[float]
    hit_p_value: Optional[float]          # one-sided, H0: hit rate = 50%
    spearman_ic: Optional[float]
    band_n: int
    band_coverage_pct: Optional[float]

    def to_dict(self) -> dict:
        return asdict(self)


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def binomial_p_value_gt_half(hits: int, n: int) -> Optional[float]:
    """Exact one-sided P(X >= hits) for X ~ Binomial(n, 0.5)."""
    if n <= 0:
        return None
    tail = sum(math.comb(n, k) for k in range(hits, n + 1))
    return min(1.0, tail / (2.0 ** n))


def _average_ranks(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values), dtype=float)
    sorted_vals = values[order]
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        ranks[order[i : j + 1]] = 0.5 * (i + j) + 1.0
        i = j + 1
    return ranks


def spearman_ic(predicted: Sequence[float], actual: Sequence[float]) -> Optional[float]:
    """Rank correlation; None when undefined (n < 3 or a constant series)."""
    p = np.asarray(predicted, dtype=float)
    a = np.asarray(actual, dtype=float)
    if len(p) < 3 or np.ptp(p) == 0.0 or np.ptp(a) == 0.0:
        return None
    rp, ra = _average_ranks(p), _average_ranks(a)
    return float(np.corrcoef(rp, ra)[0, 1])


def diebold_mariano(
    loss_baseline: Sequence[float], loss_model: Sequence[float], hac_lag: int = 0
) -> tuple[Optional[float], Optional[float]]:
    """DM test on the loss differential ``baseline - model`` (positive stat = model better).

    ``hac_lag`` should be ``(forecast horizon in anchors) - 1`` because overlapping horizons
    make the differential autocorrelated; a Bartlett-kernel long-run variance is used.
    Returns (stat, two-sided p-value), or (None, None) when undefined.
    """
    d = np.asarray(loss_baseline, dtype=float) - np.asarray(loss_model, dtype=float)
    n = len(d)
    if n < 8:
        return None, None
    mean = float(d.mean())
    centered = d - mean
    lag = max(0, min(hac_lag, n - 2))
    long_run_var = float(np.dot(centered, centered)) / n
    for k in range(1, lag + 1):
        weight = 1.0 - k / (lag + 1.0)
        long_run_var += 2.0 * weight * float(np.dot(centered[k:], centered[:-k])) / n
    if long_run_var <= 1e-12:
        return None, None
    stat = mean / math.sqrt(long_run_var / n)
    return stat, 2.0 * (1.0 - normal_cdf(abs(stat)))


def score_forecasts(samples: Sequence[Sample], hac_lag: int = 0) -> ForecastScore:
    """Score samples against the 0%-return random walk."""
    n = len(samples)
    if n == 0:
        return ForecastScore(0, None, None, None, None, None, 0, None, None, None, 0, None)

    pred = np.array([s.predicted_return_pct for s in samples], dtype=float)
    act = np.array([s.actual_return_pct for s in samples], dtype=float)
    model_err = np.abs(act - pred)
    rw_err = np.abs(act)
    mae, rw_mae = float(model_err.mean()), float(rw_err.mean())
    skill = 100.0 * (1.0 - mae / rw_mae) if rw_mae > 0 else None
    dm_stat, dm_p = diebold_mariano(rw_err, model_err, hac_lag)

    directional = [(p, a) for p, a in zip(pred, act) if abs(p) >= NEUTRAL_BAND_PCT and a != 0.0]
    hits = sum(1 for p, a in directional if (p > 0) == (a > 0))
    dir_n = len(directional)

    banded = [s for s in samples if s.band_low_return_pct is not None and s.band_high_return_pct is not None]
    covered = sum(1 for s in banded if s.band_low_return_pct <= s.actual_return_pct <= s.band_high_return_pct)

    return ForecastScore(
        n=n,
        mae_pct=round(mae, 4),
        rw_mae_pct=round(rw_mae, 4),
        mae_skill_vs_rw_pct=round(skill, 2) if skill is not None else None,
        dm_stat=round(dm_stat, 3) if dm_stat is not None else None,
        dm_p_value=round(dm_p, 4) if dm_p is not None else None,
        directional_n=dir_n,
        hit_rate_pct=round(100.0 * hits / dir_n, 1) if dir_n else None,
        hit_p_value=round(binomial_p_value_gt_half(hits, dir_n), 4) if dir_n else None,
        spearman_ic=(lambda ic: round(ic, 3) if ic is not None else None)(spearman_ic(pred, act)),
        band_n=len(banded),
        band_coverage_pct=round(100.0 * covered / len(banded), 1) if banded else None,
    )
