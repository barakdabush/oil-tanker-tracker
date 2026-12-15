"""Do scheduled-event days carry extra oil volatility beyond HAR?

Target: next-day turbulence ``lrv_1`` at row t = log(GK variance of day t+1 / sigma_t^2). Features at
row t describe *day t+1* (the day being forecast), which is fine for scheduled events because their
dates are published in advance:

  fomc      Fed rate decision day (statement 14:00 ET, before the ICE Brent settlement)
  fomc_next the trading day after a decision
  eia       weekly EIA petroleum status report (Wednesday; Thursday when that week's Monday is a US
            federal holiday)
  opec      a day on which our news shows an OPEC+ ministerial/8-country decision (see caveat)

Caveat on ``opec``: dates come from our own news (headlines reporting a decision), not an official
calendar, so they include unscheduled meetings that could not be known in advance. Treat that row as
an upper bound. CPI release dates are not included (bls.gov refuses automated downloads).

Tests: average excess turbulence on event days vs other days (Welch t), and an expanding walk-forward
(test years 2022..2026) of ridge HAR vs HAR + event dummies with HAC Diebold-Mariano p-values.

    python -m ml.event_calendar_study --base-url https://<host> [--symbol BZ=F]
"""

from __future__ import annotations

import argparse
import re

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

from ml.labels import make_labels
from ml.news_analog_eval import dm_pvalue, har_features
from ml.news_analogs import load_bars_from_api
from ml.news_spike_study import load_event_meta

# Final day of each scheduled FOMC meeting (decision day), from
# https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm (read 2026-12-15).
FOMC_DECISIONS = (
    "2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15 "
    "2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14 "
    "2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13 "
    "2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18 "
    "2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 "
    "2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09"
).split()

_OPEC_DECISION_RE = re.compile(
    r"\bopec\+?\b.*\b(?:agree[sd]?|decide[sd]?|decision|meeting|ministers?|ministerial|jmmc|"
    r"hike[sd]?|cuts?|raises?|boosts?|pause[sd]?|extend[sd]?|keeps?|holds?|output (?:increase|policy))\b",
    re.I,
)


def eia_days(start: str, end: str) -> pd.DatetimeIndex:
    hol = USFederalHolidayCalendar().holidays(start, end)
    weds = pd.date_range(start, end, freq="W-WED")
    out = [w + pd.Timedelta(days=1) if (w - pd.Timedelta(days=2)) in hol else w for w in weds]
    return pd.DatetimeIndex(out)


def opec_days_from_news(meta: pd.DataFrame) -> pd.DatetimeIndex:
    m = meta[meta["event_type"] == "opec_production_decision"].copy()
    m = m[m["headline"].fillna("").str.contains(_OPEC_DECISION_RE)]
    d = pd.to_datetime(m["first_seen_at"], utc=True, format="ISO8601").dt.tz_convert(None).dt.normalize()
    cnt = d.value_counts()
    # a decision day: at least 2 such headlines (one stray commentary piece is not a meeting)
    return pd.DatetimeIndex(sorted(cnt[cnt >= 2].index))


def _flag(dates: pd.DatetimeIndex, target_days: pd.DatetimeIndex) -> np.ndarray:
    return np.isin(dates.values.astype("datetime64[D]"), target_days.values.astype("datetime64[D]")).astype(float)


def build(bars: pd.DataFrame, meta: pd.DataFrame | None) -> pd.DataFrame:
    lab = make_labels(bars, (1,))
    har = har_features(bars, lab["sigma"])
    nxt = pd.Series(bars.index, index=bars.index).shift(-1)  # day being forecast from row t
    nd = pd.DatetimeIndex(nxt.fillna(pd.Timestamp("2100-01-01")))
    fomc = pd.DatetimeIndex(pd.to_datetime(FOMC_DECISIONS))
    tdays = bars.index
    fomc_next = pd.DatetimeIndex([tdays[tdays.searchsorted(d, side="right")] for d in fomc
                                  if tdays.searchsorted(d, side="right") < len(tdays)])
    f = pd.DataFrame({
        "fomc": _flag(nd, fomc),
        "fomc_next": _flag(nd, fomc_next),
        "eia": _flag(nd, eia_days(str(tdays.min().date()), str(tdays.max().date() + pd.Timedelta(days=7)))),
    }, index=bars.index)
    if meta is not None:
        f["opec"] = _flag(nd, opec_days_from_news(meta))
    return pd.concat([har, f, lab["lrv_1"]], axis=1).dropna()


def effects(fr: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    from sklearn.linear_model import Ridge

    base = ["har_1", "har_5", "har_22"]
    resid = fr["lrv_1"] - Ridge().fit(fr[base], fr["lrv_1"]).predict(fr[base])
    rows = []
    for c in cols:
        on, off = resid[fr[c] == 1], resid[fr[c] == 0]
        se = np.sqrt(on.var(ddof=1) / max(len(on), 1) + off.var(ddof=1) / len(off))
        diff = on.mean() - off.mean()
        rows.append({"event": c, "n_days": int(len(on)), "excess_log_var": round(diff, 3),
                     "vol_multiplier": round(float(np.exp(diff / 2)), 3), "t_stat": round(diff / se, 2)})
    return pd.DataFrame(rows)


def walk_forward(fr: pd.DataFrame, cols: list[str], years=(2022, 2023, 2024, 2025, 2026)) -> dict:
    from sklearn.linear_model import Ridge

    base = ["har_1", "har_5", "har_22"]
    yrs = fr.index.year
    lb, lm = [], []
    for y in years:
        te = np.where(yrs == y)[0]
        if not len(te):
            continue
        tr = np.arange(0, te[0] - 10)
        a, b = fr.iloc[tr], fr.iloc[te]
        pb = Ridge().fit(a[base], a["lrv_1"]).predict(b[base])
        pm = Ridge().fit(a[base + cols], a["lrv_1"]).predict(b[base + cols])
        lb.append((b["lrv_1"] - pb) ** 2)
        lm.append((b["lrv_1"] - pm) ** 2)
    lb, lm = np.concatenate(lb), np.concatenate(lm)
    return {"n": len(lb), "r2_vs_har_pct": round(100 * (1 - lm.sum() / lb.sum()), 2),
            "dm_p": round(dm_pvalue(lb, lm, lag=1), 4)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--symbol", default="BZ=F")
    args = ap.parse_args()
    bars = load_bars_from_api(args.base_url, ("BZ=F", "CL=F"))[args.symbol]
    meta = load_event_meta(args.base_url)
    fr = build(bars, meta)
    fr_fomc = fr.loc["2021-01-01":]
    print(f"{args.symbol}  rows {fr_fomc.index.min().date()}..{fr_fomc.index.max().date()} (FOMC/OPEC era)")
    print(effects(fr_fomc, ["fomc", "fomc_next", "eia", "opec"]).to_string(index=False))
    print(f"\nEIA over full history {fr.index.min().date()}..: ")
    print(effects(fr, ["eia"]).to_string(index=False))
    for cols in (["eia"], ["fomc", "fomc_next"], ["fomc", "fomc_next", "eia"], ["opec"],
                 ["fomc", "fomc_next", "eia", "opec"]):
        print(f"walk-forward 2022-2026  HAR + {cols}: {walk_forward(fr_fomc, cols)}")


if __name__ == "__main__":
    main()
