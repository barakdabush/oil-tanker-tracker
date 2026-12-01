"""Leakage / correctness tests for labels and walk-forward splits."""

import numpy as np
import pandas as pd
import pytest

from ml.cv import walk_forward_folds
from ml.labels import ewma_sigma, log_returns, make_labels, triple_barrier


def _synthetic_ohlc(n=600, seed=0):
    rng = np.random.default_rng(seed)
    r = rng.normal(0, 0.02, n)
    close = 70 * np.exp(np.cumsum(r))
    open_ = np.r_[close[0], close[:-1]] * np.exp(rng.normal(0, 0.003, n))
    span = np.abs(rng.normal(0.01, 0.004, n))
    high = np.maximum(open_, close) * np.exp(span)
    low = np.minimum(open_, close) * np.exp(-span)
    idx = pd.bdate_range("2015-01-01", periods=n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)


def test_sigma_is_causal():
    df = _synthetic_ohlc()
    s_full = ewma_sigma(log_returns(df["close"]))
    cut = 300
    s_trunc = ewma_sigma(log_returns(df["close"].iloc[: cut + 1]))
    assert np.allclose(s_full.iloc[: cut + 1].to_numpy(), s_trunc.to_numpy(), equal_nan=True)


def test_labels_at_t_ignore_data_before_horizon_and_depend_only_on_future_window():
    df = _synthetic_ohlc()
    lab = make_labels(df, horizons=(5,))
    t = 400
    # Perturb a bar strictly AFTER t+h: label at t must not change.
    df2 = df.copy()
    df2.iloc[t + 6 :, :] = df2.iloc[t + 6 :, :] * 1.5
    lab2 = make_labels(df2, horizons=(5,))
    for col in ("ret_z_5", "lrv_5", "tb_5"):
        assert lab[col].iloc[t] == lab2[col].iloc[t]
    # Perturb the horizon END bar (t+h): the return label at t must change.
    df3 = df.copy()
    df3.iloc[t + 5, :] = df3.iloc[t + 5, :] * 1.2
    assert make_labels(df3, horizons=(5,))["ret_z_5"].iloc[t] != lab["ret_z_5"].iloc[t]
    # Perturb an INTERIOR bar (t+3): the forward-vol and barrier path labels at t must change.
    df4 = df.copy()
    df4.iloc[t + 3, df4.columns.get_loc("high")] *= 1.2
    assert make_labels(df4, horizons=(5,))["lrv_5"].iloc[t] != lab["lrv_5"].iloc[t]


def test_labels_invalid_at_tail():
    df = _synthetic_ohlc()
    lab = make_labels(df, horizons=(5,))
    assert lab["ret_z_5"].iloc[-5:].isna().all()
    assert (lab["tb_5"].iloc[-5:] == -1).all()
    assert lab["ret_z_5"].iloc[-6:-5].notna().all()


def test_triple_barrier_classes():
    n = 20
    c = np.full(n, 100.0)
    sig = np.full(n, 0.01)
    hi, lo = c.copy(), c.copy()
    width = 0.01 * np.sqrt(3)
    hi[2] = 100 * np.exp(width) * 1.001  # touches upper at step 2 from t=0
    assert triple_barrier(c, hi, lo, sig, 3)[0] == 2
    hi2, lo2 = c.copy(), c.copy()
    lo2[1] = 100 * np.exp(-width) * 0.999
    assert triple_barrier(c, hi2, lo2, sig, 3)[0] == 0
    assert triple_barrier(c, c.copy(), c.copy(), sig, 3)[0] == 1  # timeout
    hi3, lo3 = c.copy(), c.copy()
    hi3[1] = 100 * np.exp(width) * 1.01
    lo3[1] = 100 * np.exp(-width) * 0.99
    assert triple_barrier(c, hi3, lo3, sig, 3)[0] == 1  # same-bar double touch -> timeout


def test_walk_forward_embargo_and_no_overlap():
    dates = np.repeat(pd.bdate_range("2008-01-01", "2024-12-31").to_numpy(), 3)  # 3 assets/day
    folds = walk_forward_folds(dates, 2016, 2024, embargo=10, val_days=252)
    assert len(folds) == 9
    uniq = np.unique(dates)
    for f in folds:
        tr, va, te = dates[f.train_mask], dates[f.val_mask], dates[f.test_mask]
        assert tr.max() < va.min() < va.max() < te.min()
        # embargo: >= 10 trading days between train end / val start, and val end / test start
        pos = {d: i for i, d in enumerate(uniq)}
        assert pos[te.min()] - pos[va.max()] > 10
        assert pos[va.min()] - pos[tr.max()] > 10
        assert not (f.train_mask & f.test_mask).any()
        assert not (f.val_mask & f.test_mask).any()
        assert not (f.train_mask & f.val_mask).any()
    # expanding
    sizes = [f.train_mask.sum() for f in folds]
    assert sizes == sorted(sizes)
