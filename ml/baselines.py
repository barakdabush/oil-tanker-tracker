"""Baselines every deep model must beat. All return quantiles in the vol-normalized label space.

 * ``unconditional``  - empirical train quantiles of the normalized return (strong in z-space)
 * ``gaussian_ewma``  - N(0,1) in z-space == random walk with RiskMetrics EWMA volatility
 * ``har``            - HAR-RV (Corsi 2009): ridge on 1d/5d/22d log-variance ratios -> scale of the quantiles
 * ``lgbm_raw``       - LightGBM on raw lagged channels (median + volatility), residual-quantile bands
"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np

from ml.config import MEDIAN_IDX, QUANTILES
from ml.dataset import Panel

_Z = np.array([NormalDist().inv_cdf(q) for q in QUANTILES])


class Unconditional:
    name = "unconditional"

    def fit(self, p: Panel, rows: np.ndarray):
        self.q = np.stack([np.quantile(p.y_ret[rows, j], QUANTILES) for j in range(len(p.horizons))])  # (H, Q)
        self.rv = p.y_rv[rows].mean(0)
        return self

    def predict(self, p: Panel, rows: np.ndarray):
        n = len(rows)
        return np.broadcast_to(self.q, (n, *self.q.shape)).copy(), np.broadcast_to(self.rv, (n, len(self.rv))).copy()


class GaussianEWMA:
    name = "gaussian_ewma"

    def fit(self, p: Panel, rows: np.ndarray):
        self.H = len(p.horizons)
        return self

    def predict(self, p: Panel, rows: np.ndarray):
        n = len(rows)
        return np.broadcast_to(_Z, (n, self.H, len(_Z))).copy(), np.zeros((n, self.H))


class HAR:
    name = "har"

    def fit(self, p: Panel, rows: np.ndarray):
        from sklearn.linear_model import Ridge

        self.models = [Ridge(alpha=1.0).fit(p.har[rows], p.y_rv[rows, j]) for j in range(len(p.horizons))]
        rv = self._rv(p, rows)
        # empirical quantiles of standardized residual-scaled returns
        self.eq = np.stack(
            [np.quantile(p.y_ret[rows, j] / np.exp(0.5 * rv[:, j]), QUANTILES) for j in range(len(p.horizons))]
        )
        return self

    def _rv(self, p, rows):
        return np.column_stack([m.predict(p.har[rows]) for m in self.models])

    def predict(self, p: Panel, rows: np.ndarray):
        rv = self._rv(p, rows)
        q = self.eq[None, :, :] * np.exp(0.5 * rv)[:, :, None]
        return q, rv


class LGBMRaw:
    """LightGBM median + volatility on raw lagged channels; bands from standardized-residual quantiles."""

    name = "lgbm_raw"
    LAG_CH = ("own_ret", "own_range", "own_gap", "own_intraday", "^VIX_chg", "^OVX_lvl", "DX-Y.NYB_ret", "XLE_ret")
    N_LAGS = 10

    def __init__(self, n_estimators: int = 150):
        self.n_estimators = n_estimators

    def _feats(self, p: Panel, rows: np.ndarray) -> np.ndarray:
        ci = [p.channels.index(c) for c in self.LAG_CH if c in p.channels]
        cols = []
        for lag in range(self.N_LAGS):
            cols.append(p.X[rows - lag][:, ci])
        cols.append(p.asset[rows][:, None].astype(np.float32))
        cols.append(p.har[rows])
        return np.hstack(cols)

    def fit(self, p: Panel, rows: np.ndarray):
        import lightgbm as lgb

        X = self._feats(p, rows)
        kw = dict(n_estimators=self.n_estimators, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                  subsample=0.7, subsample_freq=1, colsample_bytree=0.7, reg_lambda=5.0, verbose=-1, n_jobs=2)
        self.med = [lgb.LGBMRegressor(objective="huber", alpha=1.5, **kw).fit(X, p.y_ret[rows, j])
                    for j in range(len(p.horizons))]
        self.vol = [lgb.LGBMRegressor(objective="regression", **kw).fit(X, p.y_rv[rows, j].clip(-6, 6))
                    for j in range(len(p.horizons))]
        m, v = self._raw(p, rows)
        self.eq = np.stack([np.quantile((p.y_ret[rows, j] - m[:, j]) / np.exp(0.5 * v[:, j]), QUANTILES)
                            for j in range(len(p.horizons))])
        return self

    def _raw(self, p, rows):
        X = self._feats(p, rows)
        return (np.column_stack([m.predict(X) for m in self.med]),
                np.column_stack([m.predict(X) for m in self.vol]))

    def predict(self, p: Panel, rows: np.ndarray):
        m, v = self._raw(p, rows)
        q = m[:, :, None] + self.eq[None] * np.exp(0.5 * v)[:, :, None]
        return q, v


def default_baselines(with_lgbm: bool = True):
    out = [Unconditional(), GaussianEWMA(), HAR()]
    if with_lgbm:
        try:
            import lightgbm  # noqa: F401

            out.append(LGBMRaw())
        except ImportError:
            pass
    return out
