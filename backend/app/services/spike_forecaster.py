"""Chance of a big Brent move in the next session, forecast the superforecaster way.

Three forecasts are made for every session, each a probability:

* ``climatology`` (the usual rate): a "big move" is a close-to-close change at least as
  large as the 80th percentile of the last ``THRESHOLD_LOOKBACK`` sessions, so a big
  move happened on 1 session in 5 over that window: the usual rate is that share, 20%.
* ``stage1`` (the base rate): a logistic regression on recent realised swings
  (the last session, the last 5 and the last 20). Big moves cluster, so a jumpy week
  raises the chance of another big move.
* ``stage2`` (adjusted): stage 1 plus at most ``MAX_ADJUSTMENTS`` extra signals
  (event calendar, oil option volatility, and day-over-week surprises in AIS and news
  features). A signal is added only if it lowers time-series cross-validated log loss
  on the training window significantly, after a Bonferroni correction for the number
  of signals tried: each one has to earn its place.

Every forecast is scored with the Brier score, two ways:

* backtest: walk-forward over history. Each forecast is fitted only on sessions whose
  outcome was known before that forecast was made.
* live record: one forecast per session, written to ``spike_forecasts`` in the
  ``LOG_WINDOW`` just after midnight London time on the session's day, after the
  previous session has ended (23:00 London) and before ICE Brent opens (01:00 London).
  A session whose window is missed gets no live forecast. Rows are never rewritten
  except to add the outcome once the session's close is in.

Everything a forecast for session ``T`` uses is known before ``T`` opens: closes up to
the previous session, option volatility at that close, and the AIS / news snapshot of
the UTC day two days before ``T`` (the last one complete when the forecast is logged).
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import math
from zoneinfo import ZoneInfo
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional, Sequence

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.global_oil_features import OilMarketSnapshot, StraitRiskDaily
from app.models.market_bars import MarketBarDaily
from app.models.spike_forecast import SpikeForecast

logger = logging.getLogger(__name__)

SYMBOL = "BZ=F"
BIG_MOVE_QUANTILE = 0.80
THRESHOLD_LOOKBACK = 250
TRAIN_WINDOW = 1250
MIN_TRAIN_ROWS = 250
BACKTEST_SESSIONS = 500
REFIT_EVERY = 20
MAX_ADJUSTMENTS = 3
MIN_CV_GAIN = 0.001
SELECTION_ALPHA = 0.05
CV_FOLDS = 4
CV_SHARE = 0.4
MIN_PRESENT_ROWS = 40
SURPRISE_LOOKBACK_DAYS = 7
Z_CLIP = 5.0
STAGE1_C = 1.0
STAGE2_C = 0.5
LONDON = ZoneInfo("Europe/London")
# ICE Brent trades 01:00-23:00 London time. Live forecasts are logged in between, once
# the market-bars fetcher (hourly) has run after the previous session ended.
LOG_WINDOW = (time(0, 5), time(0, 55))
SIGNAL_LAG_DAYS = 2  # AIS / news day used: the last UTC day complete at log time
RUN_INTERVAL_SECONDS = 10 * 60
HISTORY_DAYS = 365 * 8

MODELS = ("climatology", "stage1", "stage2")
STAGE1_FEATURES = ("swing_1d", "swing_5d", "swing_20d")

STAGE1_LABELS = {
    "swing_1d": "Size of the last move",
    "swing_5d": "Average move, last 5 sessions",
    "swing_20d": "Average move, last 20 sessions",
}

# Daily AIS / news / strait-risk series tested as "surprise" signals: the value of the
# day before the session, against the mean of the SURPRISE_LOOKBACK_DAYS before it.
SURPRISE_SERIES: dict[str, str] = {
    "strait_of_hormuz_transits": "Hormuz transits",
    "bab_el_mandeb_transits": "Bab el-Mandeb transits",
    "suez_canal_transits": "Suez transits",
    "cape_of_good_hope_transits": "Cape of Good Hope transits",
    "anchored_waiting_count": "Tankers waiting at anchor",
    "avg_port_wait_hours": "Port wait time",
    "dark_vessels_count": "Dark tankers",
    "sts_events_24h": "Ship-to-ship encounters",
    "floating_storage_count": "Floating storage",
    "news_event_count_24h": "News events",
    "news_max_rank_24h": "Top news severity",
    "news_supply_risk_score": "News supply-risk score",
    "news_hormuz_x_transit_drop": "Hormuz news x transit drop",
    "hormuz_crisis_pressure": "Hormuz crisis pressure",
    "hormuz_incidents_count": "Hormuz incidents",
    "gdelt_strait_risk_vol": "Strait risk news volume",
}

CANDIDATE_LABELS: dict[str, str] = {
    "eia_report_day": "EIA stock report day (Wednesday)",
    "monday_gap": "Monday (weekend news gap)",
    "ovx_vs_threshold": "Oil option volatility (OVX)",
    "ovx_change_1d": "OVX one-day change",
    "vix_change_1d": "VIX one-day change",
    **{f"surprise_{k}": f"{v}: jump vs last week" for k, v in SURPRISE_SERIES.items()},
}
CANDIDATES: tuple[str, ...] = tuple(CANDIDATE_LABELS)


def next_weekday(d: date) -> date:
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


# ---------------------------------------------------------------------------
# Feature rows
# ---------------------------------------------------------------------------


@dataclass
class SpikeRows:
    """One row per session ``i``: what was known at its close, and the next session."""

    as_of: list[date]
    target: list[date]
    close: np.ndarray
    threshold: np.ndarray  # percent
    usual: np.ndarray  # share of the threshold window that was a big move (about 0.2)
    move: np.ndarray  # abs % change of the next session, nan when unknown
    y: np.ndarray  # 1.0 / 0.0, nan when unknown
    base: np.ndarray  # (n, len(STAGE1_FEATURES))
    cand: np.ndarray  # (n, len(CANDIDATES)), nan when missing
    raw: list[dict[str, Any]] = field(default_factory=list)  # human-readable inputs

    def __len__(self) -> int:
        return len(self.as_of)


def _latest_on_or_before(series: dict[date, float], dates: list[date], d: date) -> Optional[tuple[date, float]]:
    """``dates`` is the sorted key list of ``series``."""
    k = bisect.bisect_right(dates, d) - 1
    if k < 0:
        return None
    return dates[k], series[dates[k]]


def _surprise(series: dict[date, float], day: date) -> Optional[float]:
    v = series.get(day)
    if v is None:
        return None
    prev = [series[p] for p in (day - timedelta(days=k) for k in range(1, SURPRISE_LOOKBACK_DAYS + 1)) if p in series]
    if len(prev) < 4:
        return None
    mean = sum(prev) / len(prev)
    var = sum((x - mean) ** 2 for x in prev) / len(prev)
    scale = max(math.sqrt(var), 0.1 * abs(mean), 1e-6)
    return max(-Z_CLIP, min(Z_CLIP, (v - mean) / scale))


def build_rows(
    closes: Sequence[tuple[date, float]],
    daily: dict[str, dict[date, float]],
    market: dict[str, dict[date, float]],
) -> SpikeRows:
    """Build feature rows from settled closes, daily AIS/news series and market covariates.

    ``closes`` must be sorted by date and hold settled sessions only.
    ``daily`` maps a SURPRISE_SERIES key to {calendar date: value}.
    ``market`` maps "ovx" / "vix" to {trading date: close}.
    """
    dates = [d for d, _ in closes]
    px = np.array([c for _, c in closes], dtype=float)
    n = len(px)
    abs_ret = np.full(n, np.nan)
    if n > 1:
        abs_ret[1:] = np.abs(px[1:] / px[:-1] - 1.0) * 100.0

    mkt_dates = {k: sorted(v) for k, v in market.items()}

    rows_as_of: list[date] = []
    rows_target: list[date] = []
    rows_close: list[float] = []
    thr_l: list[float] = []
    usual_l: list[float] = []
    move_l: list[float] = []
    y_l: list[float] = []
    base_l: list[list[float]] = []
    cand_l: list[list[float]] = []
    raw_l: list[dict[str, Any]] = []

    for i in range(THRESHOLD_LOOKBACK, n):
        window = abs_ret[i - THRESHOLD_LOOKBACK + 1 : i + 1]
        if np.isnan(window).any():
            continue
        thr = float(np.quantile(window, BIG_MOVE_QUANTILE))
        if thr <= 0:
            continue
        last5 = float(np.mean(abs_ret[i - 4 : i + 1]))
        last20 = float(np.mean(abs_ret[i - 19 : i + 1]))
        base = [
            math.log((abs_ret[i] + 0.1 * thr) / thr),
            math.log((last5 + 0.1 * thr) / thr),
            math.log((last20 + 0.1 * thr) / thr),
        ]
        if i + 1 < n:
            target = dates[i + 1]
            move = float(abs_ret[i + 1])
            y = 1.0 if move >= thr else 0.0
        else:
            target = next_weekday(dates[i])
            move = float("nan")
            y = float("nan")
        signal_day = target - timedelta(days=SIGNAL_LAG_DAYS)

        cand: dict[str, Optional[float]] = {
            "eia_report_day": 1.0 if target.weekday() == 2 else 0.0,
            "monday_gap": 1.0 if target.weekday() == 0 else 0.0,
        }
        ovx_now = _latest_on_or_before(market.get("ovx", {}), mkt_dates.get("ovx", []), dates[i])
        ovx_prev = _latest_on_or_before(market.get("ovx", {}), mkt_dates.get("ovx", []), dates[i] - timedelta(days=1))
        ovx_fresh = ovx_now is not None and (dates[i] - ovx_now[0]).days <= 4 and ovx_now[1] > 0
        cand["ovx_vs_threshold"] = math.log((ovx_now[1] / math.sqrt(252.0)) / thr) if ovx_fresh else None
        cand["ovx_change_1d"] = (
            math.log(ovx_now[1] / ovx_prev[1])
            if ovx_fresh and ovx_prev is not None and ovx_prev[1] > 0 and ovx_prev[0] != ovx_now[0]
            else None
        )
        vix_now = _latest_on_or_before(market.get("vix", {}), mkt_dates.get("vix", []), dates[i])
        vix_prev = _latest_on_or_before(market.get("vix", {}), mkt_dates.get("vix", []), dates[i] - timedelta(days=1))
        cand["vix_change_1d"] = (
            math.log(vix_now[1] / vix_prev[1])
            if vix_now is not None
            and vix_prev is not None
            and (dates[i] - vix_now[0]).days <= 4
            and vix_now[1] > 0
            and vix_prev[1] > 0
            and vix_prev[0] != vix_now[0]
            else None
        )
        for key in SURPRISE_SERIES:
            cand[f"surprise_{key}"] = _surprise(daily.get(key, {}), signal_day)

        rows_as_of.append(dates[i])
        rows_target.append(target)
        rows_close.append(float(px[i]))
        thr_l.append(thr)
        usual_l.append(float(np.mean(window >= thr)))
        move_l.append(move)
        y_l.append(y)
        base_l.append(base)
        cand_l.append([float("nan") if cand[k] is None else float(cand[k]) for k in CANDIDATES])
        raw_l.append({
            "last_move_pct": round(float(abs_ret[i]), 2),
            "avg_move_5d_pct": round(last5, 2),
            "avg_move_20d_pct": round(last20, 2),
            "ovx": round(ovx_now[1], 2) if ovx_fresh else None,
            "signal_day": signal_day.isoformat(),
        })

    return SpikeRows(
        as_of=rows_as_of,
        target=rows_target,
        close=np.array(rows_close, dtype=float),
        threshold=np.array(thr_l, dtype=float),
        usual=np.array(usual_l, dtype=float),
        move=np.array(move_l, dtype=float),
        y=np.array(y_l, dtype=float),
        base=np.array(base_l, dtype=float).reshape(-1, len(STAGE1_FEATURES)),
        cand=np.array(cand_l, dtype=float).reshape(-1, len(CANDIDATES)),
        raw=raw_l,
    )


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


@dataclass
class LogitModel:
    """Logistic regression on standardised features; missing values sit at the mean."""

    features: list[str]
    mu: np.ndarray
    sd: np.ndarray
    coef: np.ndarray
    intercept: float

    def _z(self, X: np.ndarray) -> np.ndarray:
        Z = (X - self.mu) / self.sd
        Z = np.where(np.isnan(Z), 0.0, Z)
        return np.clip(Z, -Z_CLIP, Z_CLIP)

    def predict(self, X: np.ndarray) -> np.ndarray:
        logit = self._z(X) @ self.coef + self.intercept
        return 1.0 / (1.0 + np.exp(-logit))


def _column_stats(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mean and std per column over present values; an all-missing column gets (0, 1)."""
    k = X.shape[1]
    mu, sd = np.zeros(k), np.ones(k)
    for j in range(k):
        col = X[:, j]
        col = col[~np.isnan(col)]
        if len(col):
            mu[j] = float(col.mean())
            s = float(col.std())
            sd[j] = s if s > 1e-9 else 1.0
    return mu, sd


def _newton_logit(Z: np.ndarray, y: np.ndarray, C: float, iters: int = 50) -> tuple[np.ndarray, float]:
    """L2-penalised logistic regression (intercept unpenalised), fitted by Newton's method.

    Minimises sum(log loss) + ||w||^2 / (2C), the same objective as scikit-learn's
    ``LogisticRegression(C=C)``.
    """
    n, k = Z.shape
    A = np.column_stack([np.ones(n), Z])
    beta = np.zeros(k + 1)
    p0 = float(np.clip(y.mean(), 1e-4, 1 - 1e-4))
    beta[0] = math.log(p0 / (1 - p0))
    reg = np.full(k + 1, 1.0 / C)
    reg[0] = 0.0
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-(A @ beta)))
        grad = A.T @ (p - y) + reg * beta
        w = p * (1 - p)
        H = (A * w[:, None]).T @ A + np.diag(reg) + 1e-9 * np.eye(k + 1)
        step = np.linalg.solve(H, grad)
        beta -= step
        if float(np.max(np.abs(step))) < 1e-8:
            break
    return beta[1:], float(beta[0])


def _fit_logit(X: np.ndarray, y: np.ndarray, features: list[str], C: float) -> Optional[LogitModel]:
    if len(y) < 30 or len(set(y.tolist())) < 2:
        return None
    mu, sd = _column_stats(X)
    model = LogitModel(features=list(features), mu=mu, sd=sd, coef=np.zeros(X.shape[1]), intercept=0.0)
    model.coef, model.intercept = _newton_logit(model._z(X), y.astype(float), C)
    return model


def _log_loss(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _design(rows: SpikeRows, idx: np.ndarray, features: Sequence[str]) -> np.ndarray:
    cols = []
    for f in features:
        if f in STAGE1_FEATURES:
            cols.append(rows.base[idx, STAGE1_FEATURES.index(f)])
        else:
            cols.append(rows.cand[idx, CANDIDATES.index(f)])
    if not cols:
        return np.zeros((len(idx), 0))
    return np.column_stack(cols)


def _cv_losses(rows: SpikeRows, train_idx: np.ndarray, features: Sequence[str], C: float) -> Optional[np.ndarray]:
    """Per-row out-of-sample log loss from expanding-window CV over the last CV_SHARE of the training rows."""
    m = len(train_idx)
    start = int(m * (1 - CV_SHARE))
    edges = np.linspace(start, m, CV_FOLDS + 1).astype(int)
    parts: list[np.ndarray] = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a or a < 60:
            continue
        fit_idx, val_idx = train_idx[:a], train_idx[a:b]
        model = _fit_logit(_design(rows, fit_idx, features), rows.y[fit_idx], list(features), C)
        if model is None:
            return None
        p = np.clip(model.predict(_design(rows, val_idx, features)), 1e-6, 1 - 1e-6)
        y = rows.y[val_idx]
        parts.append(-(y * np.log(p) + (1 - y) * np.log(1 - p)))
    return np.concatenate(parts) if parts else None


def _required_z(tests: int) -> float:
    """One-sided z for a 5% false-pick rate across ``tests`` candidates (Bonferroni)."""
    from statistics import NormalDist

    return NormalDist().inv_cdf(1 - SELECTION_ALPHA / max(1, tests))


def select_adjustments(rows: SpikeRows, train_idx: np.ndarray) -> list[str]:
    """Forward selection. A candidate is added only if its out-of-sample gain is significant.

    Each step tries every remaining candidate and takes the one that lowers CV log loss
    most. It is kept only if the per-row loss reduction is at least MIN_CV_GAIN on
    average and its paired z-score clears the Bonferroni bar for the number of
    candidates tried: a noise feature then gets in about 5% of the time at most.
    """
    chosen: list[str] = []
    current = _cv_losses(rows, train_idx, list(STAGE1_FEATURES), STAGE2_C)
    if current is None:
        return chosen
    cv_rows = train_idx[int(len(train_idx) * (1 - CV_SHARE)) :]
    eligible = []
    for k, name in enumerate(CANDIDATES):
        col = rows.cand[cv_rows, k]
        present = col[~np.isnan(col)]
        if len(present) >= MIN_PRESENT_ROWS and float(np.std(present)) > 1e-9:
            eligible.append(name)
    while len(chosen) < MAX_ADJUSTMENTS:
        remaining = [n for n in eligible if n not in chosen]
        best_name, best_losses = None, None
        for name in remaining:
            losses = _cv_losses(rows, train_idx, [*STAGE1_FEATURES, *chosen, name], STAGE2_C)
            if losses is not None and len(losses) == len(current) and (
                best_losses is None or losses.mean() < best_losses.mean()
            ):
                best_name, best_losses = name, losses
        if best_name is None or best_losses is None:
            break
        gain = current - best_losses
        se = float(gain.std(ddof=1)) / math.sqrt(len(gain)) if len(gain) > 1 else 0.0
        if gain.mean() < MIN_CV_GAIN or se <= 0 or gain.mean() / se < _required_z(len(remaining)):
            break
        chosen.append(best_name)
        current = best_losses
    return chosen


@dataclass
class FittedSet:
    stage1: Optional[LogitModel]
    stage2: Optional[LogitModel]


def fit_all(rows: SpikeRows, upto: int) -> Optional[FittedSet]:
    """Fit on rows whose outcome is known strictly before row ``upto`` is forecast."""
    idx = np.arange(max(0, upto - TRAIN_WINDOW), upto)
    idx = idx[~np.isnan(rows.y[idx])]
    if len(idx) < MIN_TRAIN_ROWS:
        return None
    s1 = _fit_logit(_design(rows, idx, STAGE1_FEATURES), rows.y[idx], list(STAGE1_FEATURES), STAGE1_C)
    chosen = select_adjustments(rows, idx)
    if chosen:
        feats2 = [*STAGE1_FEATURES, *chosen]
        s2 = _fit_logit(_design(rows, idx, feats2), rows.y[idx], feats2, STAGE2_C)
    else:
        s2 = s1  # nothing earned a place: stage 2 is the base rate
    return FittedSet(stage1=s1, stage2=s2)


def _predict_row(fitted: FittedSet, rows: SpikeRows, t: int) -> dict[str, float]:
    one = np.array([t])
    out = {"climatology": float(rows.usual[t])}
    if fitted.stage1 is not None:
        out["stage1"] = float(fitted.stage1.predict(_design(rows, one, fitted.stage1.features))[0])
    if fitted.stage2 is not None:
        out["stage2"] = float(fitted.stage2.predict(_design(rows, one, fitted.stage2.features))[0])
    return out


def run_backtest(rows: SpikeRows, sessions: int = BACKTEST_SESSIONS, refit_every: int = REFIT_EVERY) -> list[dict[str, Any]]:
    """Walk-forward: forecast each of the last ``sessions`` labelled rows, refitting every ``refit_every``.

    A row ``i``'s outcome is the move of session ``i + 1``, which is the close of row
    ``i + 1``: so when row ``t`` is forecast, rows ``< t`` are all known and none later.
    """
    labelled = np.where(~np.isnan(rows.y))[0]
    if len(labelled) == 0:
        return []
    eval_idx = labelled[-sessions:]
    out: list[dict[str, Any]] = []
    fitted: Optional[FittedSet] = None
    since_fit = refit_every
    for t in eval_idx:
        if fitted is None or since_fit >= refit_every:
            fitted = fit_all(rows, int(t))
            since_fit = 0
        since_fit += 1
        if fitted is None:
            continue
        probs = _predict_row(fitted, rows, int(t))
        out.append({
            "as_of_date": rows.as_of[t],
            "target_date": rows.target[t],
            "threshold_pct": float(rows.threshold[t]),
            "spot_close": float(rows.close[t]),
            "move_pct": float(rows.move[t]),
            "outcome": bool(rows.y[t] == 1.0),
            "probs": probs,
            "adjustments": list(fitted.stage2.features[len(STAGE1_FEATURES):]) if fitted.stage2 else [],
        })
    return out


def explain_stage2(fitted: FittedSet, rows: SpikeRows, t: int) -> list[dict[str, Any]]:
    """Each adjustment's effect in percentage points: forecast with it, minus with it at its mean."""
    model = fitted.stage2
    if model is None:
        return []
    X = _design(rows, np.array([t]), model.features)
    p_all = float(model.predict(X)[0])
    out = []
    for j, name in enumerate(model.features):
        if name in STAGE1_FEATURES:
            continue
        X0 = X.copy()
        X0[0, j] = np.nan  # sits at the training mean
        delta = p_all - float(model.predict(X0)[0])
        raw_val = X[0, j]
        out.append({
            "feature": name,
            "label": CANDIDATE_LABELS.get(name, name),
            "value": None if np.isnan(raw_val) else round(float(raw_val), 3),
            "delta_pp": round(delta * 100.0, 1),
        })
    return out


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

CALIBRATION_EDGES = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 1.0001)


def brier(probs: Sequence[float], outcomes: Sequence[bool]) -> Optional[float]:
    if not probs:
        return None
    return float(np.mean([(p - (1.0 if o else 0.0)) ** 2 for p, o in zip(probs, outcomes)]))


def calibration_bins(probs: Sequence[float], outcomes: Sequence[bool]) -> list[dict[str, Any]]:
    out = []
    for lo, hi in zip(CALIBRATION_EDGES[:-1], CALIBRATION_EDGES[1:]):
        sel = [(p, o) for p, o in zip(probs, outcomes) if lo <= p < hi]
        if not sel:
            continue
        out.append({
            "bin": f"{int(lo * 100)}–{min(100, int(round(hi * 100)))}%",
            "n": len(sel),
            "mean_forecast_pct": round(100.0 * sum(p for p, _ in sel) / len(sel), 1),
            "observed_pct": round(100.0 * sum(1 for _, o in sel if o) / len(sel), 1),
        })
    return out


def auc(probs: Sequence[float], outcomes: Sequence[bool]) -> Optional[float]:
    """Chance a random big-move session got a higher forecast than a random calm one (ties count half)."""
    pos = [p for p, o in zip(probs, outcomes) if o]
    neg = [p for p, o in zip(probs, outcomes) if not o]
    if not pos or not neg:
        return None
    neg_sorted = np.sort(np.array(neg))
    wins = 0.0
    for p in pos:
        lo = np.searchsorted(neg_sorted, p, side="left")
        hi = np.searchsorted(neg_sorted, p, side="right")
        wins += lo + 0.5 * (hi - lo)
    return float(wins / (len(pos) * len(neg)))


def skill_z(probs: Sequence[float], ref: Sequence[float], outcomes: Sequence[bool]) -> Optional[float]:
    """Paired z-score of the Brier improvement over ``ref``; about 2 or more means it is unlikely to be luck."""
    y = np.array([1.0 if o else 0.0 for o in outcomes])
    d = (np.array(ref) - y) ** 2 - (np.array(probs) - y) ** 2
    if len(d) < 3:
        return None
    se = float(d.std(ddof=1)) / math.sqrt(len(d))
    return float(d.mean() / se) if se > 0 else None


def score_records(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Brier score per model, skill vs climatology, and calibration. ``records`` carry probs + outcome."""
    common = [r for r in records if all(m in r["probs"] for m in MODELS) and r.get("outcome") is not None]
    if not common:
        return {"n": 0}
    outcomes = [bool(r["outcome"]) for r in common]
    scores = {m: brier([r["probs"][m] for r in common], outcomes) for m in MODELS}
    ref = scores["climatology"]
    skill = {
        m: (round(100.0 * (1.0 - scores[m] / ref), 1) if ref and scores[m] is not None else None)
        for m in ("stage1", "stage2")
    }
    return {
        "n": len(common),
        "start": min(r["target_date"] for r in common).isoformat(),
        "end": max(r["target_date"] for r in common).isoformat(),
        "big_move_rate_pct": round(100.0 * sum(outcomes) / len(outcomes), 1),
        "brier": {m: (round(v, 4) if v is not None else None) for m, v in scores.items()},
        "skill_pct": skill,
        "calibration": {m: calibration_bins([r["probs"][m] for r in common], outcomes) for m in ("stage1", "stage2")},
        "auc": {m: _round(auc([r["probs"][m] for r in common], outcomes), 3) for m in ("stage1", "stage2")},
        "skill_z": {
            m: _round(skill_z([r["probs"][m] for r in common], [r["probs"]["climatology"] for r in common], outcomes), 2)
            for m in ("stage1", "stage2")
        },
    }


def _round(v: Optional[float], nd: int) -> Optional[float]:
    return None if v is None else round(v, nd)


def pick_headline(backtest_score: dict[str, Any]) -> str:
    """Use stage 2 only if it scored better than stage 1 in the backtest."""
    b = backtest_score.get("brier") or {}
    s1, s2 = b.get("stage1"), b.get("stage2")
    if s1 is None:
        return "climatology"
    if s2 is not None and s2 < s1:
        return "stage2"
    return "stage1"


# ---------------------------------------------------------------------------
# Database layer
# ---------------------------------------------------------------------------


async def load_inputs(
    db: AsyncSession, now_utc: datetime
) -> tuple[list[tuple[date, float]], dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    """Settled sessions are those before today's London date: ICE Brent's day ends 23:00 London."""
    session_day = now_utc.astimezone(LONDON).date()
    today_utc = now_utc.astimezone(timezone.utc).date()
    since = today_utc - timedelta(days=HISTORY_DAYS)
    bar_rows = (
        await db.execute(
            select(MarketBarDaily.symbol, MarketBarDaily.bar_date, MarketBarDaily.close)
            .where(
                MarketBarDaily.symbol.in_((SYMBOL, "^OVX", "^VIX")),
                MarketBarDaily.bar_date >= since,
                MarketBarDaily.bar_date < session_day,  # settled sessions only
            )
            .order_by(MarketBarDaily.bar_date.asc())
        )
    ).all()
    closes: list[tuple[date, float]] = []
    market: dict[str, dict[date, float]] = {"ovx": {}, "vix": {}}
    for sym, d, c in bar_rows:
        if c is None or not math.isfinite(float(c)) or float(c) <= 0:
            continue
        if d.weekday() >= 5:
            continue  # weekend rows are partial quotes, not settled sessions
        if sym == SYMBOL:
            closes.append((d, float(c)))
        elif sym == "^OVX":
            market["ovx"][d] = float(c)
        else:
            market["vix"][d] = float(c)

    daily: dict[str, dict[date, float]] = {k: {} for k in SURPRISE_SERIES}
    snap_cols = [k for k in SURPRISE_SERIES if hasattr(OilMarketSnapshot, k)]
    snap_rows = (
        await db.execute(
            select(OilMarketSnapshot.snapshot_date, *[getattr(OilMarketSnapshot, k) for k in snap_cols])
            .where(OilMarketSnapshot.snapshot_date >= since, OilMarketSnapshot.snapshot_date < today_utc)
        )
    ).all()
    for row in snap_rows:
        for k, v in zip(snap_cols, row[1:]):
            if v is not None and math.isfinite(float(v)):
                daily[k][row[0]] = float(v)
    risk_cols = [k for k in SURPRISE_SERIES if hasattr(StraitRiskDaily, k)]
    risk_rows = (
        await db.execute(
            select(StraitRiskDaily.date, *[getattr(StraitRiskDaily, k) for k in risk_cols])
            .where(StraitRiskDaily.date >= since, StraitRiskDaily.date < today_utc)
        )
    ).all()
    for row in risk_rows:
        for k, v in zip(risk_cols, row[1:]):
            if v is not None and math.isfinite(float(v)):
                daily[k][row[0]] = float(v)
    return closes, daily, market


def _row_values(
    as_of: date, model: str, source: str, target: date, threshold: float, prob: float, spot: float,
    details: Optional[dict[str, Any]] = None, move: Optional[float] = None, outcome: Optional[bool] = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "as_of_date": as_of,
        "model": model,
        "source": source,
        "target_date": target,
        "threshold_pct": round(threshold, 3),
        "probability": round(prob, 4),
        "spot_close": spot,
        "details": details,
        "realized_move_pct": None if move is None else round(move, 3),
        "outcome": outcome,
        "scored_at": now if outcome is not None else None,
    }


async def store_backtest(db: AsyncSession, records: list[dict[str, Any]]) -> int:
    await db.execute(delete(SpikeForecast).where(SpikeForecast.source == "backtest"))
    values = []
    for r in records:
        for m in MODELS:
            if m not in r["probs"]:
                continue
            values.append(_row_values(
                r["as_of_date"], m, "backtest", r["target_date"], r["threshold_pct"], r["probs"][m], r["spot_close"],
                details={"adjustments": r["adjustments"]} if m == "stage2" else None,
                move=r["move_pct"], outcome=r["outcome"],
            ))
    for k in range(0, len(values), 500):
        await db.execute(pg_insert(SpikeForecast).values(values[k : k + 500]))
    return len(values)


def live_log_due(as_of: date, now_utc: datetime) -> bool:
    """True only inside LOG_WINDOW (London time) on the morning of the session after ``as_of``:
    the previous session has ended, the next one has not opened."""
    target = next_weekday(as_of)
    london = now_utc.astimezone(LONDON)
    return london.date() == target and LOG_WINDOW[0] <= london.time() < LOG_WINDOW[1]


async def log_live_forecast(
    db: AsyncSession, rows: SpikeRows, fitted: FittedSet, headline: str, now_utc: datetime
) -> int:
    t = len(rows) - 1
    if t < 0 or not np.isnan(rows.y[t]):
        return 0  # the newest row already has an outcome: its session has settled
    if not live_log_due(rows.as_of[t], now_utc):
        return 0
    probs = _predict_row(fitted, rows, t)
    details = {
        "headline": headline,
        "inputs": rows.raw[t],
        "adjustments": explain_stage2(fitted, rows, t),
        "logged_at": now_utc.isoformat(),
        "logged_before_open": True,
    }
    written = 0
    for m, p in probs.items():
        stmt = pg_insert(SpikeForecast).values(
            _row_values(rows.as_of[t], m, "live", rows.target[t], float(rows.threshold[t]), p, float(rows.close[t]),
                        details=details if m == "stage2" else {"headline": headline, "logged_before_open": True})
        ).on_conflict_do_nothing(index_elements=["as_of_date", "model", "source"])
        res = await db.execute(stmt)
        written += res.rowcount or 0
    return written


async def score_live(db: AsyncSession, closes: list[tuple[date, float]]) -> int:
    pending = (
        await db.execute(
            select(SpikeForecast).where(SpikeForecast.source == "live", SpikeForecast.outcome.is_(None))
        )
    ).scalars().all()
    if not pending:
        return 0
    dates = [d for d, _ in closes]
    scored = 0
    for row in pending:
        k = bisect.bisect_right(dates, row.as_of_date)
        if k >= len(closes) or not row.spot_close:
            continue
        target_date, close = closes[k]
        move = abs(close / float(row.spot_close) - 1.0) * 100.0
        row.target_date = target_date
        row.realized_move_pct = round(move, 3)
        row.outcome = bool(move >= float(row.threshold_pct))
        row.scored_at = datetime.now(timezone.utc)
        scored += 1
    return scored


_RUN_LOCK = asyncio.Lock()


async def run_once(db: AsyncSession, now_utc: Optional[datetime] = None, *, rebuild_backtest: bool = True) -> dict[str, Any]:
    now_utc = now_utc or datetime.now(timezone.utc)
    async with _RUN_LOCK:
        closes, daily, market = await load_inputs(db, now_utc)
        if len(closes) < THRESHOLD_LOOKBACK + MIN_TRAIN_ROWS + 5:
            return {"status": "not_enough_history", "sessions": len(closes)}
        rows = await asyncio.to_thread(build_rows, closes, daily, market)
        scored = await score_live(db, closes)
        stats: dict[str, Any] = {"sessions": len(closes), "rows": len(rows), "live_scored": scored}
        if rebuild_backtest:
            records = await asyncio.to_thread(run_backtest, rows)
            stats["backtest_rows"] = await store_backtest(db, records)
            headline = pick_headline(score_records(records))
        else:
            headline = await current_headline(db)
        if np.isnan(rows.y[-1]) and live_log_due(rows.as_of[-1], now_utc):
            fitted = await asyncio.to_thread(fit_all, rows, len(rows) - 1)
            if fitted is not None:
                stats["live_logged"] = await log_live_forecast(db, rows, fitted, headline, now_utc)
        stats["headline"] = headline
        await db.commit()
        return stats


async def _backtest_records_from_db(db: AsyncSession) -> list[dict[str, Any]]:
    return await _records_from_db(db, "backtest")


async def _records_from_db(db: AsyncSession, source: str) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(SpikeForecast).where(SpikeForecast.source == source).order_by(SpikeForecast.as_of_date.asc())
        )
    ).scalars().all()
    by_day: dict[date, dict[str, Any]] = {}
    for r in rows:
        rec = by_day.setdefault(r.as_of_date, {
            "as_of_date": r.as_of_date,
            "target_date": r.target_date,
            "threshold_pct": r.threshold_pct,
            "move_pct": r.realized_move_pct,
            "outcome": r.outcome,
            "probs": {},
            "details": {},
        })
        rec["probs"][r.model] = float(r.probability)
        if r.details:
            rec["details"][r.model] = r.details
    return list(by_day.values())


async def current_headline(db: AsyncSession) -> str:
    return pick_headline(score_records(await _backtest_records_from_db(db)))


async def build_spike_outlook(db: AsyncSession) -> dict[str, Any]:
    """Everything the Market page shows: latest live forecast, backtest and live scorecards."""
    backtest = await _backtest_records_from_db(db)
    # Only forecasts logged before their session opened count in the live record.
    live = [
        r for r in await _records_from_db(db, "live")
        if any((d or {}).get("logged_before_open") for d in r["details"].values())
    ]
    bt_score = score_records(backtest)
    headline = pick_headline(bt_score)

    usage: dict[str, int] = {}
    for r in backtest:
        for name in (r["details"].get("stage2") or {}).get("adjustments", []):
            usage[name] = usage.get(name, 0) + 1
    feature_usage = sorted(
        (
            {"feature": k, "label": CANDIDATE_LABELS.get(k, k), "share_pct": round(100.0 * v / len(backtest), 1)}
            for k, v in usage.items()
        ),
        key=lambda x: -x["share_pct"],
    ) if backtest else []

    latest = None
    if live:
        r = live[-1]
        s2 = r["details"].get("stage2") or {}
        latest = {
            "as_of_date": r["as_of_date"].isoformat(),
            "target_date": r["target_date"].isoformat() if r["target_date"] else None,
            "threshold_pct": round(float(r["threshold_pct"]), 2),
            "probabilities_pct": {m: round(100.0 * p, 1) for m, p in r["probs"].items()},
            "headline_model": (s2.get("headline") or (r["details"].get("stage1") or {}).get("headline") or headline),
            "inputs": s2.get("inputs"),
            "adjustments": s2.get("adjustments", []),
            "logged_at": s2.get("logged_at"),
            "realized_move_pct": r["move_pct"],
            "outcome": r["outcome"],
        }

    recent_live = [
        {
            "target_date": r["target_date"].isoformat() if r["target_date"] else None,
            "probability_pct": round(100.0 * r["probs"].get(headline, r["probs"].get("stage1", 0.0)), 1),
            "realized_move_pct": r["move_pct"],
            "threshold_pct": round(float(r["threshold_pct"]), 2),
            "outcome": r["outcome"],
        }
        for r in live[-30:]
    ]

    return {
        "symbol": SYMBOL,
        "headline_model": headline,
        "latest": latest,
        "backtest": {**bt_score, "feature_usage": feature_usage},
        "live": {**score_records(live), "recent": recent_live, "pending": sum(1 for r in live if r["outcome"] is None)},
        "log_window_london": f"{LOG_WINDOW[0].strftime('%H:%M')}–{LOG_WINDOW[1].strftime('%H:%M')}",
    }


class SpikeForecaster:
    """Worker task: log the next session's forecast, score past ones, rebuild the backtest daily."""

    async def run_periodic(self) -> None:
        await asyncio.sleep(120)
        last_backtest_day: Optional[date] = None
        while True:
            try:
                now = datetime.now(timezone.utc)
                rebuild = last_backtest_day != now.date()
                async with async_session() as db:
                    stats = await run_once(db, now, rebuild_backtest=rebuild)
                if rebuild and stats.get("status") != "not_enough_history":
                    last_backtest_day = now.date()
                logger.info("SpikeForecaster: %s", stats)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("SpikeForecaster error: %s", exc)
            await asyncio.sleep(RUN_INTERVAL_SECONDS)
