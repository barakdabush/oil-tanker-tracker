"""Walk-forward test: do embedding-analog news features add skill over HAR (volatility) and zero (direction)?

Usage (read-only access to production through the debug API; credentials injected by the caller's proxy
or passed with --token):

    python -m ml.news_analog_eval --base-url https://<host> [--symbol BZ=F] [--out report.json]

Models per horizon h, fitted on an expanding window with an embargo of ``max(h)`` trading days,
tested one calendar year at a time:

  volatility target ``lrv_h`` (log forward GK variance / sigma^2)
    har         ridge on HAR 1d/5d/22d log-variance ratios (the existing baseline)
    har+cat     + category-matched analog turbulence (control: no embeddings)
    har+emb     + embedding-matched analog turbulence and match quality

  direction target ``ret_z_h`` (vol-normalised forward return)
    zero        random walk (0)
    cat         ridge on category analog return
    emb         ridge on embedding analog return

Reported: out-of-sample R^2 vs the baseline, HAC Diebold-Mariano p-value (one-sided, model better),
Spearman IC and hit rate for direction.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from ml.labels import garman_klass_var, make_labels
from ml.news_analogs import (
    AnalogConfig,
    build_analog_features,
    load_bars_from_api,
    load_events_from_api,
    prepare_events,
)


def har_features(bars: pd.DataFrame, sigma: pd.Series) -> pd.DataFrame:
    gk = garman_klass_var(bars["open"], bars["high"], bars["low"], bars["close"])
    ls = np.log(sigma ** 2)
    return pd.DataFrame(
        {
            "har_1": (np.log(gk) - ls).clip(-5, 5),
            "har_5": (np.log(gk.rolling(5).mean()) - ls).clip(-5, 5),
            "har_22": (np.log(gk.rolling(22).mean()) - ls).clip(-5, 5),
        },
        index=bars.index,
    )


def dm_pvalue(loss_base: np.ndarray, loss_model: np.ndarray, lag: int) -> float:
    """One-sided HAC Diebold-Mariano p-value for H1: model loss < base loss."""
    d = np.asarray(loss_base, float) - np.asarray(loss_model, float)
    n = len(d)
    if n < 10:
        return float("nan")
    dc = d - d.mean()
    var = (dc @ dc) / n
    for k in range(1, min(lag, n - 1) + 1):
        var += 2.0 * (1.0 - k / (lag + 1.0)) * (dc[k:] @ dc[:-k]) / n
    if var <= 0:
        return float("nan")
    t = d.mean() / math.sqrt(var / n)
    return 0.5 * math.erfc(t / math.sqrt(2.0))


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    ra = pd.Series(a).rank().to_numpy()
    rb = pd.Series(b).rank().to_numpy()
    if ra.std() == 0 or rb.std() == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def _ridge(Xtr, ytr, Xte, alpha=1.0):
    from sklearn.linear_model import Ridge

    return Ridge(alpha=alpha).fit(Xtr, ytr).predict(Xte)


def evaluate(frame: pd.DataFrame, horizons: tuple[int, ...], test_years: tuple[int, ...]) -> list[dict]:
    """``frame``: daily rows with HAR, analog features and labels (NaN-free rows only)."""
    embargo = max(horizons)
    years = frame.index.year
    rows = []
    for h in horizons:
        vol_specs = {
            "har": ["har_1", "har_5", "har_22"],
            "har+cat": ["har_1", "har_5", "har_22", f"cat_rv_{h}", "an_on"],
            "har+emb": ["har_1", "har_5", "har_22", f"an_rv_{h}", "an_sim", "an_on"],
        }
        dir_specs = {"cat": [f"cat_ret_{h}"], "emb": [f"an_ret_{h}"]}
        preds: dict[str, list] = {k: [] for k in [*vol_specs, "zero", *dir_specs]}
        y_rv_all, y_ret_all, raw_emb, raw_cat = [], [], [], []
        for y in test_years:
            te = np.where(years == y)[0]
            if len(te) == 0:
                continue
            tr_end = te[0] - embargo
            tr = np.arange(0, max(tr_end, 0))
            if len(tr) < 150:
                continue
            Ftr, Fte = frame.iloc[tr], frame.iloc[te]
            for name, cols in vol_specs.items():
                preds[name].append(_ridge(Ftr[cols], Ftr[f"lrv_{h}"], Fte[cols]))
            preds["zero"].append(np.zeros(len(te)))
            for name, cols in dir_specs.items():
                preds[name].append(_ridge(Ftr[cols], Ftr[f"ret_z_{h}"], Fte[cols], alpha=10.0))
            y_rv_all.append(Fte[f"lrv_{h}"].to_numpy())
            y_ret_all.append(Fte[f"ret_z_{h}"].to_numpy())
            raw_emb.append(Fte[f"an_ret_{h}"].to_numpy())
            raw_cat.append(Fte[f"cat_ret_{h}"].to_numpy())
        if not y_rv_all:
            continue
        yv, yr = np.concatenate(y_rv_all), np.concatenate(y_ret_all)
        P = {k: np.concatenate(v) for k, v in preds.items()}
        base_v = (yv - P["har"]) ** 2
        for name in ("har+cat", "har+emb"):
            lv = (yv - P[name]) ** 2
            rows.append({
                "target": "volatility", "horizon": h, "model": name, "baseline": "har", "n": len(yv),
                "r2_vs_baseline_pct": round(100 * (1 - lv.sum() / base_v.sum()), 2),
                "dm_p": round(dm_pvalue(base_v, lv, lag=h), 4),
            })
        base_r = yr ** 2
        for name, raw in (("cat", np.concatenate(raw_cat)), ("emb", np.concatenate(raw_emb))):
            lr = (yr - P[name]) ** 2
            rows.append({
                "target": "direction", "horizon": h, "model": name, "baseline": "zero", "n": len(yr),
                "r2_vs_baseline_pct": round(100 * (1 - lr.sum() / base_r.sum()), 2),
                "dm_p": round(dm_pvalue(base_r, lr, lag=h), 4),
                "ic_raw": round(spearman(raw, yr), 4),
                "hit_rate": round(float(np.mean(np.sign(P[name]) == np.sign(yr))), 4),
            })
    return rows


def build_frame(base_url: str, symbol: str, cfg: AnalogConfig, token: str) -> pd.DataFrame:
    ev, emb = prepare_events(load_events_from_api(base_url, token))
    bars = load_bars_from_api(base_url, ("BZ=F", "CL=F"), token)[symbol]
    feats = build_analog_features(ev, emb, bars, cfg)
    labels = make_labels(bars, cfg.horizons)
    har = har_features(bars, labels["sigma"])
    return pd.concat([har, feats, labels], axis=1).dropna()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--token", default="proxy-injected")
    ap.add_argument("--symbol", default="BZ=F")
    ap.add_argument("--test-years", default="2023,2024,2025,2026")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cfg = AnalogConfig()
    frame = build_frame(args.base_url, args.symbol, cfg, args.token)
    test_years = tuple(int(y) for y in args.test_years.split(","))
    rows = evaluate(frame, cfg.horizons, test_years)
    print(f"{args.symbol}: {len(frame)} rows {frame.index.min().date()} -> {frame.index.max().date()}")
    print(pd.DataFrame(rows).to_string(index=False))
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"generated_at": datetime.now(timezone.utc).isoformat(), "symbol": args.symbol,
                       "config": cfg.__dict__, "rows": rows}, f, indent=2)


if __name__ == "__main__":
    main()
