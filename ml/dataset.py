"""Panel dataset: raw multi-channel windows + multi-task labels for the pooled energy complex.

Inputs are RAW series (log-returns / intrabar ranges / levels), not engineered indicators.
Each channel is a ``(value, observed_mask)`` pair; missing values are 0 with mask 0.
Everything at row ``t`` uses data <= t (causal).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from ml.config import ASSETS, COVARIATES, HORIZONS, LOOKBACK, MIN_HISTORY
from ml.labels import garman_klass_var, make_labels

_LEVEL_SYMS = {"^VIX", "^OVX"}
_DIFF_SYMS = {"^TNX"}


def _sc(x: pd.Series) -> pd.Series:
    """Percent-ish units -> roughly unit scale, clipped (oil had a -300% day in 2020)."""
    return x.clip(-15.0, 15.0) / 2.0


def _pct_log_ret(c: pd.Series) -> pd.Series:
    return 100.0 * np.log(c / c.shift(1))


def _causal_z(s: pd.Series, win: int, min_periods: int) -> pd.Series:
    mu = s.rolling(win, min_periods=min_periods).mean()
    sd = s.rolling(win, min_periods=min_periods).std()
    return ((s - mu) / sd.replace(0, np.nan)).clip(-5, 5)


def _own_channels(df: pd.DataFrame) -> dict[str, pd.Series]:
    o, h, l, c, v = df["open"], df["high"], df["low"], df["close"], df["volume"]
    pc = c.shift(1)
    ch = {
        "own_ret": _sc(100 * np.log(c / pc)),
        "own_gap": _sc(100 * np.log(o / pc)),
        "own_intraday": _sc(100 * np.log(c / o)),
        "own_hi": _sc(100 * np.log(h / o)),
        "own_lo": _sc(100 * np.log(l / o)),
        "own_range": _sc(100 * np.log(h / l)),
    }
    lv = np.log1p(v.where(v > 0))
    ch["own_vol_z"] = _causal_z(lv, 60, 20) / 2.0
    return ch


def _cov_channels(sym: str, df: pd.DataFrame) -> dict[str, pd.Series]:
    c = df["close"]
    if sym in _LEVEL_SYMS:
        out = {f"{sym}_lvl": (np.log(c) - 3.0), f"{sym}_chg": _sc(_pct_log_ret(c))}
        if sym == "^OVX":
            ovx_lr = np.log(c / c.shift(1))
            ovx_v = np.log(ovx_lr.rolling(22, min_periods=22).std().clip(lower=1e-4))
            out["ovx_vol_22d"] = (ovx_v + 3.0).clip(-5.0, 5.0) / 2.0
            out["ovx_vol_z"] = _causal_z(ovx_v, 60, 20) / 2.0
        return out
    if sym in _DIFF_SYMS:
        return {f"{sym}_dchg": (c.diff() / 0.5).clip(-5, 5)}
    return {f"{sym}_ret": _sc(_pct_log_ret(c))}


def _extra_channels(extras: dict[str, pd.DataFrame], idx: pd.DatetimeIndex) -> tuple[dict, dict]:
    """Release-dated sources -> as-of-aligned causal z-scored channels + days-since-update channels."""
    vals: dict[str, pd.Series] = {}
    obs: dict[str, pd.Series] = {}
    for src, frame in extras.items():
        if src.startswith("_") or frame is None or not len(frame):
            continue
        frame = frame.sort_index()
        avail = pd.Series(frame.index, index=frame.index)
        for col in frame.columns:
            s = frame[col].astype(float)
            z = _causal_z(s, 156, 20)
            aligned = z.reindex(idx, method="ffill")
            vals[f"x_{src}_{col}"] = aligned / 2.0
            obs[f"x_{src}_{col}"] = aligned.notna().astype(float)
        last_pub = avail.reindex(idx, method="ffill")
        days = (pd.Series(idx, index=idx) - last_pub).dt.days
        vals[f"x_{src}_age"] = (days.clip(0, 60) / 30.0)
        obs[f"x_{src}_age"] = days.notna().astype(float)
    return vals, obs


def _feldman_interaction_channels(
    own_ret: pd.Series,
    idx: pd.DatetimeIndex,
    phys_news: pd.DataFrame,
) -> dict[str, pd.Series]:
    """Stationary, zero-lookahead Feldman (2013) continuation-vs-reversal interaction channels.

    Maps each calendar day's physical-shock event count to the *strictly next* trading day,
    flags days exceeding the trailing 60-trading-day 65th percentile, and splits ``own_ret``
    into ``feldman_ret_phys`` (backed by physical shock) and ``feldman_ret_nophys`` (quiet/chatter).
    Pre-news dates remain NaN so the missingness mask cleanly sets M=0.
    """
    n = len(idx)
    raw = np.zeros(n, dtype=np.float64)
    dates_arr = idx.to_numpy(dtype="datetime64[D]")
    first_pos = n
    col = phys_news["phys_cnt"] if "phys_cnt" in phys_news.columns else phys_news.iloc[:, 0]
    for nd, cnt in col.items():
        c_val = float(cnt)
        if not np.isfinite(c_val) or c_val <= 0.0:
            continue
        d_np = np.datetime64(pd.Timestamp(nd).date(), "D")
        pos = int(np.searchsorted(dates_arr, d_np, side="right"))
        if pos < n:
            raw[pos] += c_val
            if pos < first_pos:
                first_pos = pos

    shock = np.full(n, np.nan, dtype=np.float64)
    for i in range(first_pos + 20, n):
        q65 = float(np.quantile(raw[max(first_pos, i - 60) : i], 0.65))
        shock[i] = 1.0 if raw[i] > q65 else 0.0

    r_arr = own_ret.to_numpy(dtype=np.float64)
    return {
        "feldman_ret_phys": pd.Series(r_arr * shock, index=idx),
        "feldman_ret_nophys": pd.Series(r_arr * (1.0 - shock), index=idx),
    }


@dataclass
class Panel:
    X: np.ndarray                 # (N, C) float32 values
    M: np.ndarray                 # (N, C) float32 observed masks
    asset: np.ndarray             # (N,) int64
    date: np.ndarray              # (N,) datetime64[D]
    row_t: np.ndarray             # (N,) position within its asset
    sigma: np.ndarray             # (N,) daily EWMA vol (log-return units)
    close: np.ndarray             # (N,)
    y_ret: np.ndarray             # (N, H) vol-normalized forward returns
    y_rv: np.ndarray              # (N, H) log fwd GK-var / sigma^2
    y_tb: np.ndarray              # (N, H) {0,1,2} or -1
    har: np.ndarray               # (N, 3) causal HAR log-ratio features
    channels: list[str]
    assets: tuple[str, ...]
    horizons: tuple[int, ...]
    lookback: int
    labeled_rows: np.ndarray      # row indices usable for train/eval (full window + all labels valid)
    live_rows: np.ndarray         # last row of each asset (inference)
    meta: dict = field(default_factory=dict)

    @property
    def n_channels(self) -> int:
        return self.X.shape[1]

    def batch(self, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Gather ``(B, L, C)`` value/mask windows ending at ``rows`` (rows must have row_t >= L-1)."""
        idx = rows[:, None] + np.arange(-self.lookback + 1, 1)[None, :]
        return self.X[idx], self.M[idx], self.asset[rows]


def _spread_channels(bars: dict[str, pd.DataFrame]) -> dict[str, pd.Series]:
    """Causal 60d-z-scored physical oil spreads: futures curve, crack spreads, Brent-WTI, OVX/VIX."""
    pairs = (
        ("spd_curve_z", "USO", "USL"),        # front-month vs 12m roll yield (backwardation/contango)
        ("spd_curve_dbo_z", "USO", "DBO"),    # front-month vs optimum-yield futures curve
        ("spd_brent_etf_z", "BNO", "USO"),    # roll-adjusted Brent vs WTI ETF spread
        ("spd_crack_rb_z", "RB=F", "CL=F"),   # gasoline crack spread
        ("spd_crack_ho_z", "HO=F", "CL=F"),   # diesel / heating oil crack spread
        ("spd_brent_wti_z", "BZ=F", "CL=F"),  # seaborne Brent vs US WTI spread
        ("spd_ovx_vix_z", "^OVX", "^VIX"),    # oil-specific fear vs equity fear
        ("spd_gold_oil_z", "GC=F", "BZ=F"),   # safe-haven gold vs crude macro risk-off ratio
    )
    out: dict[str, pd.Series] = {}
    for name, a, b in pairs:
        if a in bars and b in bars and len(bars[a]) and len(bars[b]):
            ca, cb = bars[a]["close"], bars[b]["close"]
            joined = pd.concat([ca.rename("a"), cb.rename("b")], axis=1).dropna()
            if len(joined) >= 30:
                ratio = np.log(joined["a"].clip(lower=1e-6) / joined["b"].clip(lower=1e-6))
                out[name] = _causal_z(ratio, 60, 20) / 2.0
    return out


def build_panel(
    bars: dict[str, pd.DataFrame],
    assets: tuple[str, ...] = ASSETS,
    covariates: tuple[str, ...] = COVARIATES,
    extras: Optional[dict[str, pd.DataFrame]] = None,
    horizons: tuple[int, ...] = HORIZONS,
    lookback: int = LOOKBACK,
    start: str = "2007-06-01",
) -> Panel:
    assets = tuple(a for a in assets if a in bars and len(bars[a]) > lookback + 100)
    ret_by_energy = {
        a: _sc(_pct_log_ret(bars[a]["close"])) for a in ASSETS if a in bars and len(bars[a])
    }
    cov_frames: dict[str, pd.Series] = {}
    for s in covariates:
        if s in bars and len(bars[s]):
            cov_frames.update(_cov_channels(s, bars[s]))
    cov_frames.update(_spread_channels(bars))
    ovx_close = bars["^OVX"]["close"] if ("^OVX" in bars and len(bars["^OVX"])) else None

    xs, ms, assets_i, dates, row_t, sig, close = [], [], [], [], [], [], []
    yr, yv, yt, har = [], [], [], []
    channels: list[str] = []
    for ai, a in enumerate(assets):
        df = bars[a].loc[start:].copy() if start else bars[a].copy()
        idx = df.index
        labels = make_labels(df, horizons)

        gk = garman_klass_var(df["open"], df["high"], df["low"], df["close"])
        ls = np.log(labels["sigma"] ** 2)
        har_1 = (np.log(gk) - ls).clip(-5.0, 5.0)
        har_5 = (np.log(gk.rolling(5).mean()) - ls).clip(-5.0, 5.0)
        har_22 = (np.log(gk.rolling(22).mean()) - ls).clip(-5.0, 5.0)
        har_f = np.column_stack([har_1, har_5, har_22])

        cols: dict[str, pd.Series] = {
            "own_har_1d": har_1,
            "own_har_5d": har_5,
            "own_har_22d": har_22,
        }
        cols.update(_own_channels(df))
        if ovx_close is not None:
            ovx_d = (ovx_close.reindex(idx) / 100.0) / np.sqrt(252.0)
            rv_22d = np.sqrt(gk.rolling(22).mean())
            vrp_raw = (np.log(ovx_d.clip(lower=1e-4)) - np.log(rv_22d.clip(lower=1e-4))).clip(-3.0, 3.0)
            cols["own_vrp_log"] = vrp_raw / 2.0
            cols["own_vrp_z"] = _causal_z(vrp_raw, 60, 20) / 2.0
        for e, r in ret_by_energy.items():
            cols[f"en_{e}_ret"] = r.reindex(idx)
        for name, s in cov_frames.items():
            cols[name] = s.reindex(idx)
        dow = idx.day_of_week.to_numpy()
        mon = idx.month.to_numpy()
        cal = {
            "cal_dow_sin": np.sin(2 * np.pi * dow / 5), "cal_dow_cos": np.cos(2 * np.pi * dow / 5),
            "cal_mon_sin": np.sin(2 * np.pi * mon / 12), "cal_mon_cos": np.cos(2 * np.pi * mon / 12),
        }
        ev, eo = _extra_channels(extras or {}, idx)
        cols.update(ev)
        if extras and "_feldman_phys_news" in extras and extras["_feldman_phys_news"] is not None:
            cols.update(_feldman_interaction_channels(cols["own_ret"], idx, extras["_feldman_phys_news"]))

        vals = pd.DataFrame(cols, index=idx)
        mask = vals.notna().astype(np.float32)
        for k, o in eo.items():
            mask[k] = o.to_numpy(np.float32)
        for k, v in cal.items():
            vals[k] = v
            mask[k] = 1.0
        if not channels:
            channels = list(vals.columns)
        vals = vals[channels] if set(channels) <= set(vals.columns) else vals.reindex(columns=channels)
        mask = mask.reindex(columns=channels).fillna(0.0)
        vals = vals.replace([np.inf, -np.inf], np.nan)
        mask = mask.where(vals.notna(), 0.0)

        n = len(df)
        xs.append(vals.fillna(0.0).to_numpy(np.float32))
        ms.append(mask.to_numpy(np.float32))
        assets_i.append(np.full(n, ai, dtype=np.int64))
        dates.append(idx.to_numpy().astype("datetime64[D]"))
        row_t.append(np.arange(n))
        sig.append(labels["sigma"].to_numpy(float))
        close.append(df["close"].to_numpy(float))
        yr.append(np.column_stack([labels[f"ret_z_{h}"] for h in horizons]))
        yv.append(np.column_stack([labels[f"lrv_{h}"] for h in horizons]))
        yt.append(np.column_stack([labels[f"tb_{h}"] for h in horizons]).astype(np.int64))
        har.append(har_f)

    cat = lambda L: np.concatenate(L, axis=0)  # noqa: E731
    X, M, asset_arr, date_arr, rt, sg, cl = cat(xs), cat(ms), cat(assets_i), cat(dates), cat(row_t), cat(sig), cat(close)
    Yr, Yv, Yt, Har = cat(yr), cat(yv), cat(yt), cat(har)

    ok = (
        (rt >= lookback - 1)
        & (rt >= MIN_HISTORY)
        & np.isfinite(sg)
        & np.isfinite(Yr).all(1)
        & np.isfinite(Yv).all(1)
        & (Yt >= 0).all(1)
        & np.isfinite(Har).all(1)
    )
    labeled = np.where(ok)[0]
    live = np.array([np.where(asset_arr == ai)[0][-1] for ai in range(len(assets))], dtype=np.int64)
    return Panel(
        X=X, M=M, asset=asset_arr, date=date_arr, row_t=rt, sigma=sg, close=cl,
        y_ret=Yr.astype(np.float32), y_rv=Yv.astype(np.float32), y_tb=Yt, har=Har.astype(np.float32),
        channels=channels, assets=assets, horizons=tuple(horizons), lookback=lookback,
        labeled_rows=labeled, live_rows=live,
    )
