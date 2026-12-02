"""Dataset invariants on synthetic bars (no network)."""

import numpy as np
import pandas as pd

from ml.dataset import build_panel


def _bars(n=900, seed=0, start="2010-01-01"):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n)
    c = 60 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    o = np.r_[c[0], c[:-1]] * np.exp(rng.normal(0, 0.003, n))
    sp = np.abs(rng.normal(0.01, 0.003, n))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * np.exp(sp), "low": np.minimum(o, c) * np.exp(-sp),
                         "close": c, "volume": rng.integers(1000, 5000, n).astype(float)}, index=idx)


def _panel():
    bars = {"BZ=F": _bars(seed=1), "CL=F": _bars(seed=2), "^VIX": _bars(seed=3).assign(volume=0.0)}
    # knock out a stretch of VIX to create missingness
    bars["^VIX"] = bars["^VIX"].drop(bars["^VIX"].index[300:340])
    return build_panel(bars, assets=("BZ=F", "CL=F"), covariates=("^VIX",), lookback=60, start="2010-01-01")


def test_masked_entries_are_zero_valued():
    p = _panel()
    assert np.all(p.X[p.M == 0] == 0.0)
    assert np.isfinite(p.X).all()


def test_missing_vix_stretch_is_masked_not_imputed():
    p = _panel()
    ci = p.channels.index("^VIX_lvl")
    assert (p.M[:, ci] == 0).sum() > 30


def test_windows_never_cross_assets_and_end_at_row():
    p = _panel()
    rows = p.labeled_rows[::50]
    x, m, a = p.batch(rows)
    assert x.shape == (len(rows), 60, p.n_channels)
    for r in rows:
        window_assets = p.asset[r - 59 : r + 1]
        assert (window_assets == p.asset[r]).all()


def test_labeled_rows_have_full_labels_and_history():
    p = _panel()
    L = p.labeled_rows
    assert (p.row_t[L] >= 59).all()
    assert np.isfinite(p.y_ret[L]).all() and (p.y_tb[L] >= 0).all()
    assert len(p.live_rows) == 2


def test_interleaved_cftc_eia_extras_no_nan_wipe():
    from ml.data_sources import _format_extras
    from ml.dataset import _extra_channels

    rows = []
    start = pd.Timestamp("2022-01-04")  # Tuesday
    for w in range(30):
        tue = start + pd.Timedelta(days=7 * w)
        fri = tue + pd.Timedelta(days=3)
        rows.append({"report_date": tue, "cftc_mm_long": 200000 + w * 100, "cftc_mm_short": 100000,
                     "cftc_mm_net": 100000 + w * 100, "cftc_open_interest": 1800000,
                     "eia_crude_stocks_kbbl": np.nan, "eia_cushing_stocks_kbbl": np.nan,
                     "eia_spr_stocks_kbbl": np.nan, "eia_refinery_util_pct": np.nan})
        rows.append({"report_date": fri, "cftc_mm_long": np.nan, "cftc_mm_short": np.nan,
                     "cftc_mm_net": np.nan, "cftc_open_interest": np.nan,
                     "eia_crude_stocks_kbbl": 420000 + w * 50, "eia_cushing_stocks_kbbl": 30000,
                     "eia_spr_stocks_kbbl": 400000, "eia_refinery_util_pct": 90.0})
    fw = pd.DataFrame(rows)
    extras = _format_extras(fw, pd.DataFrame())
    assert len(extras["cftc"]) == 30 and len(extras["eia"]) == 30
    idx = pd.bdate_range("2022-06-01", "2022-07-29")
    vals, obs = _extra_channels(extras, idx)
    # After 20+ weekly warm-up observations, every business day should be observed (no alternating NaN wipes)
    assert obs["x_cftc_cftc_mm_net"].mean() == 1.0
    assert obs["x_eia_eia_crude_stocks_kbbl"].mean() == 1.0

