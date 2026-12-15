import numpy as np
import pandas as pd

from ml.news_analogs import AnalogConfig, build_analog_features, entry_rows, prepare_events


def _bars(n=400, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n)
    r = rng.normal(0, 0.01, n)
    c = 80 * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.003, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.003, n)))
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "volume": 1.0}, index=idx)


def _events(bars, dim=16, seed=1, per_day=2):
    rng = np.random.default_rng(seed)
    a, b = rng.normal(size=dim), rng.normal(size=dim)
    rows = []
    for i, d in enumerate(bars.index[:-1]):
        for j in range(per_day):
            kind = "A" if (i + j) % 2 == 0 else "B"
            v = (a if kind == "A" else b) + 0.05 * rng.normal(size=dim)
            rows.append({"id": len(rows), "first_seen_at": (d + pd.Timedelta(hours=10)).tz_localize("UTC").isoformat(),
                         "event_type": kind, "rule_severity": 0.8, "distinct_sources": 2, "embedding": v.tolist()})
    return pd.DataFrame(rows)


def test_entry_row_is_strictly_after_event_day():
    idx = pd.bdate_range("2024-01-01", periods=5)  # Mon..Fri
    t = pd.Series(["2024-01-01T23:59:00+00:00", "2024-01-05T09:00:00+00:00", "2023-12-30T12:00:00+00:00"])
    assert entry_rows(t, idx).tolist() == [1, 5, 0]


def test_features_do_not_depend_on_future_prices():
    bars = _bars()
    ev, emb = prepare_events(_events(bars))
    cfg = AnalogConfig(min_pool=50)
    f1 = build_analog_features(ev, emb, bars, cfg)
    cut = 300
    shocked = bars.copy()
    shocked.iloc[cut + 1:, :4] *= 3.0  # rewrite every price after row `cut`
    f2 = build_analog_features(ev, emb, shocked, cfg)
    pd.testing.assert_frame_equal(f1.iloc[: cut + 1], f2.iloc[: cut + 1])


def test_detects_planted_signal():
    bars = _bars(seed=3)
    raw = _events(bars, per_day=1)
    ev, emb = prepare_events(raw)
    t_e = entry_rows(ev["first_seen_at"], bars.index)
    # plant: the day after an "A" event entry row, price jumps up 3%; after "B", down 3%
    c = bars["close"].to_numpy().copy()
    for k, t in zip(ev["event_type"], t_e):
        if t + 1 < len(c):
            c[t + 1:] *= 1.03 if k == "A" else 0.97
    bars = bars.assign(close=c, open=np.r_[c[0], c[:-1]],
                       high=np.maximum(np.r_[c[0], c[:-1]], c) * 1.001,
                       low=np.minimum(np.r_[c[0], c[:-1]], c) * 0.999)
    f = build_analog_features(ev, emb, bars, AnalogConfig(window_rows=1, top_events=1, min_pool=50))
    kind_today = pd.Series(np.nan, index=bars.index, dtype=object)
    for k, t in zip(ev["event_type"], t_e):
        if t < len(kind_today):
            kind_today.iloc[t] = k
    ok = f["an_ret_1"].notna() & kind_today.notna()
    a = f.loc[ok & (kind_today == "A"), "an_ret_1"].mean()
    b = f.loc[ok & (kind_today == "B"), "an_ret_1"].mean()
    assert a > 0.3 and b < -0.3
