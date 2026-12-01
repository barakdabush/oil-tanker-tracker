import numpy as np

from ml.config import QUANTILES
from ml.evaluate import apply_band_scale, fit_band_scale


def test_band_scale_restores_coverage():
    rng = np.random.default_rng(0)
    n = 20000
    y = rng.normal(size=(n, 1)) * 2.0  # true sd 2
    from scipy.stats import norm
    q = np.stack([norm.ppf(p) for p in QUANTILES])[None, None, :].repeat(n, 0)  # model thinks sd 1
    s = fit_band_scale(q, y)
    cal = apply_band_scale(q, s)
    cov = np.mean((y[:, 0] >= cal[:, 0, 1]) & (y[:, 0] <= cal[:, 0, 5]))
    assert abs(cov - 0.70) < 0.02
    assert 1.5 < s[0] < 3.0
