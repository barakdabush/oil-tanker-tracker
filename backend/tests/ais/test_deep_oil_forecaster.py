"""Tests for pure-NumPy + onnxruntime deep oil forecaster serving."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import time

import numpy as np
import pytest

from app.services.deep_oil_forecaster import (
    build_live_window,
    load_bundle_bytes,
    predict_deep_model_from_bars,
)


def _synth_bars(seed: int, n: int = 220, base: float = 75.0) -> list[dict]:
    rng = np.random.default_rng(seed)
    d0 = date(2025, 1, 2)
    out = []
    px = base
    cur = d0
    for _ in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        ret = rng.normal(0.0, 0.015)
        o = px * np.exp(rng.normal(0.0, 0.004))
        c = px * np.exp(ret)
        h = max(o, c) * np.exp(abs(rng.normal(0.0, 0.008)))
        l = min(o, c) * np.exp(-abs(rng.normal(0.0, 0.008)))
        out.append({
            "bar_date": cur,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": float(rng.integers(50_000, 200_000)),
        })
        px = c
        cur += timedelta(days=1)
    return out


def test_build_live_window_pure_numpy():
    """Verify pure-NumPy feature builder runs with zero pandas/torch dependencies."""
    all_syms = (
        "BZ=F", "CL=F", "RB=F", "HO=F", "NG=F",
        "DX-Y.NYB", "^VIX", "^OVX", "FRO", "STNG", "XLE", "HG=F", "FXI", "^TNX", "USO", "USL",
    )
    bars_list = {s: _synth_bars(i + 1, n=200, base=20.0 + i * 5.0) for i, s in enumerate(all_syms)}
    channels = [
        "own_har_1d", "own_har_5d", "own_har_22d",
        "own_ret", "own_gap", "own_intraday", "own_hi", "own_lo", "own_range", "own_vol_z",
        "en_BZ=F_ret", "en_CL=F_ret", "^VIX_lvl", "^TNX_dchg",
        "spd_curve_z", "spd_crack_rb_z", "spd_brent_wti_z", "spd_ovx_vix_z",
        "cal_dow_sin", "cal_mon_cos",
    ]
    x, m, as_of, last_close, sigma = build_live_window(bars_list, "BZ=F", channels, lookback=120)
    assert x.shape == (1, 120, len(channels))
    assert m.shape == (1, 120, len(channels))
    assert as_of == bars_list["BZ=F"][-1]["bar_date"]
    assert abs(last_close - bars_list["BZ=F"][-1]["close"]) < 1e-6
    assert sigma > 0 and np.isfinite(x).all()
    assert m.mean() > 0.9


def test_build_live_window_matches_ml_dataset():
    """Verify pure-NumPy backend feature builder matches ml/dataset.py to within 1e-4."""
    pd = pytest.importorskip("pandas")
    import sys

    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from ml.config import ASSETS, COVARIATES
    from ml.dataset import build_panel

    all_syms = ASSETS + COVARIATES
    bars_list = {s: _synth_bars(i + 1, n=260, base=20.0 + i * 5.0) for i, s in enumerate(all_syms)}
    bars_df = {
        s: pd.DataFrame(rows).assign(date=lambda d: pd.to_datetime(d["bar_date"])).set_index("date").drop(columns="bar_date")
        for s, rows in bars_list.items()
    }
    panel = build_panel(bars_df, start="2025-01-01", lookback=120)
    brent_live = panel.live_rows[0]
    x_ml, m_ml, _ = panel.batch(np.array([brent_live]))

    x_be, m_be, as_of, last_close, sigma = build_live_window(bars_list, "BZ=F", panel.channels, lookback=120)
    assert as_of == bars_list["BZ=F"][-1]["bar_date"]
    assert abs(last_close - bars_list["BZ=F"][-1]["close"]) < 1e-6
    assert abs(sigma - float(panel.sigma[brent_live])) < 1e-5
    assert np.array_equal(m_be, m_ml)
    assert np.allclose(x_be, x_ml, atol=1e-4)


def test_real_v2_onnx_bundle_inference_if_present():
    """Smoke-test real exported 10-model ONNX bundle if present locally."""
    bundle_path = Path(__file__).resolve().parents[3] / "ml" / "runs" / "final_v2_ens" / "deep_quantile_bundle.pkl.gz"
    if not bundle_path.is_file():
        pytest.skip("local ONNX bundle not present")

    bundle = load_bundle_bytes(bundle_path.read_bytes(), cache_key="test")
    assert len(bundle.sessions) == 10

    all_syms = ("BZ=F", "CL=F", "RB=F", "HO=F", "NG=F",
                "DX-Y.NYB", "^VIX", "^OVX", "FRO", "STNG", "XLE", "HG=F", "FXI", "^TNX", "USO", "USL")
    bars_list = {s: _synth_bars(i + 10, n=260, base=70.0) for i, s in enumerate(all_syms)}

    t0 = time.perf_counter()
    fc = predict_deep_model_from_bars(bars_list, "BZ=F", bundle)
    ms = (time.perf_counter() - t0) * 1000.0

    assert fc.symbol == "BZ=F"
    assert fc.n_models == 10
    assert set(fc.horizons.keys()) == {"1d", "3d", "5d", "7d", "10d"}
    for h_key, h in fc.horizons.items():
        assert h.band90_low_usd <= h.band70_low_usd <= h.predicted_price_usd <= h.band70_high_usd <= h.band90_high_usd
        assert abs((h.prob_up_pct + h.prob_range_pct + h.prob_down_pct) - 100.0) <= 0.3
        assert h.expected_vol_pct > 0
        if h.conviction == "Low":
            assert h.direction == "neutral"
    assert ms < 2000.0


def test_low_conviction_always_emits_neutral_direction():
    """Verify Low-conviction predictions (|z| < 0.05) never emit bullish/bearish calls."""
    from app.services.deep_oil_forecaster import _LoadedBundle

    class _DummySession:
        def run(self, _outputs, _feed):
            # 5 horizons x 7 quantiles: h0 has small +0.04 z (Low), h1 has +0.08 z (Medium), h2 has -0.15 z (High)
            q = np.zeros((1, 5, 7), dtype=np.float32)
            base = np.array([-1.6, -1.0, -0.5, 0.0, 0.5, 1.0, 1.6], dtype=np.float32)
            for j, med in enumerate((0.04, 0.08, -0.15, -0.02, 0.0)):
                q[0, j, :] = base + med
            rv = np.zeros((1, 5), dtype=np.float32)
            tb = np.full((1, 5, 3), 1.0 / 3.0, dtype=np.float32)
            return q, rv, tb

    bundle = _LoadedBundle(
        "dummy",
        [_DummySession()],
        {
            "assets": ["BZ=F"],
            "channels": ["own_ret"],
            "horizons": [1, 3, 5, 7, 10],
            "lookback": 120,
        },
    )
    bars = {"BZ=F": _synth_bars(42, n=200, base=80.0)}
    fc = predict_deep_model_from_bars(bars, "BZ=F", bundle)
    assert fc.horizons["1d"].conviction == "Low"
    assert fc.horizons["1d"].direction == "neutral"
    assert fc.horizons["3d"].conviction == "Medium"
    assert fc.horizons["3d"].direction == "bullish"
    assert fc.horizons["5d"].conviction == "High"
    assert fc.horizons["5d"].direction == "bearish"
    assert fc.horizons["7d"].conviction == "Low"
    assert fc.horizons["7d"].direction == "neutral"


@pytest.mark.asyncio
async def test_market_bars_fetcher_backfills_sparse_symbols_individually():
    """New symbols with <200 bars (e.g. BNO, DBO) must request 'max' while populated ones use '1mo'."""
    from unittest.mock import AsyncMock, MagicMock, patch
    from app.services.market_bars_fetcher import MarketBarsFetcher

    seen_ranges: dict[str, str] = {}

    async def fake_fetch(self, client, symbol, range_str):
        seen_ranges[symbol] = range_str
        return []

    mock_session = MagicMock()
    mock_res = MagicMock()
    mock_res.all.return_value = [("BZ=F", 4800), ("BNO", 29), ("DBO", 29)]
    mock_session.execute = AsyncMock(return_value=mock_res)
    mock_session.commit = AsyncMock()
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=mock_session)
    cm.__aexit__ = AsyncMock(return_value=False)

    fetcher = MarketBarsFetcher()
    with patch("app.services.market_bars_fetcher.async_session", return_value=cm), patch.object(
        MarketBarsFetcher, "_fetch_symbol", fake_fetch
    ):
        await fetcher.fetch_and_store(symbols=("BZ=F", "BNO", "DBO"))

    assert seen_ranges == {"BZ=F": "1mo", "BNO": "max", "DBO": "max"}



def test_conformal_band_scales_and_news_vol_z_channel():
    """Verify band_scales adjusts 70%/90% bands around median without shifting median, and news_vol_z populates."""
    from app.services.deep_oil_forecaster import _LoadedBundle

    class _DummySession:
        def run(self, _outputs, _feed):
            q = np.zeros((1, 5, 7), dtype=np.float32)
            base = np.array([-1.6, -1.0, -0.5, 0.0, 0.5, 1.0, 1.6], dtype=np.float32)
            for j in range(5):
                q[0, j, :] = base + 0.15
            rv = np.zeros((1, 5), dtype=np.float32)
            tb = np.full((1, 5, 3), 1.0 / 3.0, dtype=np.float32)
            return q, rv, tb

    bars = {"BZ=F": _synth_bars(7, n=200, base=80.0)}
    news_counts = {b["bar_date"]: float(1 + (i % 7)) for i, b in enumerate(bars["BZ=F"])}

    meta_raw = {"assets": ["BZ=F"], "channels": ["own_ret", "news_vol_z"], "horizons": [1, 3, 5, 7, 10], "lookback": 120}
    meta_cal = {**meta_raw, "band_scales": [0.75, 0.75, 0.75, 0.75, 0.75]}

    x, m, _, _, _ = build_live_window(bars, "BZ=F", ["own_ret", "news_vol_z"], lookback=120, news_counts_by_date=news_counts)
    assert m[0, :, 1].mean() > 0.9
    assert np.isfinite(x[0, :, 1]).all() and np.std(x[0, :, 1]) > 0.05

    fc_raw = predict_deep_model_from_bars(bars, "BZ=F", _LoadedBundle("r", [_DummySession()], meta_raw), news_counts_by_date=news_counts)
    fc_cal = predict_deep_model_from_bars(bars, "BZ=F", _LoadedBundle("c", [_DummySession()], meta_cal), news_counts_by_date=news_counts)
    for hk in ("1d", "5d", "10d"):
        assert fc_cal.horizons[hk].predicted_price_usd == fc_raw.horizons[hk].predicted_price_usd
        raw_w = fc_raw.horizons[hk].band70_high_usd - fc_raw.horizons[hk].band70_low_usd
        cal_w = fc_cal.horizons[hk].band70_high_usd - fc_cal.horizons[hk].band70_low_usd
        assert cal_w < raw_w * 0.80


def test_feldman_interaction_channels_parity_with_ml_dataset():
    """Verify pure-NumPy Feldman channels in build_live_window match ml/dataset.py exactly (values + masks)."""
    pd = pytest.importorskip("pandas")
    import sys

    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from ml.config import ASSETS, COVARIATES
    from ml.dataset import build_panel

    all_syms = ASSETS + COVARIATES
    bars_list = {s: _synth_bars(i + 1, n=260, base=20.0 + i * 5.0) for i, s in enumerate(all_syms)}
    # Create physical-shock counts starting halfway through history (so earlier dates test M=0)
    bz_dates = [b["bar_date"] for b in bars_list["BZ=F"]]
    phys_counts = {d: float((i % 5) + (3 if i % 7 == 0 else 0)) for i, d in enumerate(bz_dates[100:])}

    bars_df = {
        s: pd.DataFrame(rows).assign(date=lambda d: pd.to_datetime(d["bar_date"])).set_index("date").drop(columns="bar_date")
        for s, rows in bars_list.items()
    }
    phys_df = pd.DataFrame(
        {"phys_cnt": list(phys_counts.values())},
        index=pd.to_datetime(list(phys_counts.keys())),
    ).sort_index()

    panel = build_panel(bars_df, extras={"_feldman_phys_news": phys_df}, start="2025-01-01", lookback=120)
    assert "feldman_ret_phys" in panel.channels
    assert "feldman_ret_nophys" in panel.channels

    brent_live = panel.live_rows[0]
    x_ml, m_ml, _ = panel.batch(np.array([brent_live]))
    x_be, m_be, _, _, _ = build_live_window(
        bars_list, "BZ=F", panel.channels, lookback=120, news_counts_by_date=phys_counts
    )
    assert np.array_equal(m_be, m_ml)
    assert np.allclose(x_be, x_ml, atol=1e-4)

    # Check mutual exclusivity & sum-to-own_ret identity on observed rows
    i_ret = panel.channels.index("own_ret")
    i_p = panel.channels.index("feldman_ret_phys")
    i_np = panel.channels.index("feldman_ret_nophys")
    obs = m_be[0, :, i_p] == 1.0
    assert obs.sum() > 80
    assert np.allclose(x_be[0, obs, i_p] + x_be[0, obs, i_np], x_be[0, obs, i_ret], atol=1e-5)
    assert np.allclose(x_be[0, obs, i_p] * x_be[0, obs, i_np], 0.0, atol=1e-6)
