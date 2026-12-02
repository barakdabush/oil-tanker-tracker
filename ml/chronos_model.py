"""Chronos-2 (pretrained 120M-param foundation model) zero-shot challenger, in the same label space.

The model forecasts ``log(close)`` for the next ``max(h)`` trading days with covariates as past-only
context; quantiles of the horizon-``h`` log-return are mapped to vol-normalized space:

    ret_z_h quantile = (q_logC[t+h] - logC[t]) / (sigma_t * sqrt(h))

Optional dependency: ``pip install chronos-forecasting`` (weights download from Hugging Face).
Evaluated on a subsample of test dates (``stride``) because CPU inference is the bottleneck.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ml.config import HORIZONS, QUANTILES
from ml.dataset import Panel

COV_CHANNELS = ("DX-Y.NYB_ret", "^VIX_lvl", "^OVX_lvl", "FRO_ret", "XLE_ret", "HG=F_ret", "^TNX_dchg")


class ChronosChallenger:
    name = "chronos2_zeroshot"

    def __init__(self, model_id: str = "amazon/chronos-2", device: str = "cpu", context: int = 256,
                 batch_size: int = 64):
        from chronos import Chronos2Pipeline  # noqa: WPS433 (optional dep)

        self.pipe = Chronos2Pipeline.from_pretrained(model_id, device_map=device)
        self.context, self.batch_size = context, batch_size

    def predict(self, panel: Panel, rows: np.ndarray, use_covariates: bool = True):
        """Return (quantiles (N,H,Q), rv=None-like zeros) for ``rows``."""
        H = max(panel.horizons)
        cov_idx = [panel.channels.index(c) for c in COV_CHANNELS if c in panel.channels] if use_covariates else []
        out = np.full((len(rows), len(panel.horizons), len(QUANTILES)), np.nan, dtype=np.float32)
        for start in range(0, len(rows), self.batch_size):
            chunk = rows[start : start + self.batch_size]
            frames = []
            for k, r in enumerate(chunk):
                sl = slice(r - self.context + 1, r + 1)
                # reconstruct log-close up to r from stored closes (same asset guaranteed by row_t)
                valid = panel.row_t[r] >= self.context - 1
                if not valid:
                    continue
                df = pd.DataFrame({
                    "item_id": f"s{start + k}",
                    "timestamp": pd.date_range("2000-01-03", periods=self.context, freq="B"),
                    "target": np.log(panel.close[sl]),
                })
                for ci in cov_idx:
                    df[panel.channels[ci]] = panel.X[sl, ci]
                frames.append(df)
            if not frames:
                continue
            pred = self.pipe.predict_df(
                pd.concat(frames), prediction_length=H, quantile_levels=list(QUANTILES),
                id_column="item_id", timestamp_column="timestamp", target="target",
            )
            for k, r in enumerate(chunk):
                if panel.row_t[r] < self.context - 1:
                    continue
                g = pred[pred["item_id"] == f"s{start + k}"].sort_values("timestamp")
                logc_t = np.log(panel.close[r])
                for j, h in enumerate(panel.horizons):
                    qs = np.array([g.iloc[h - 1][str(q)] for q in QUANTILES], dtype=float)
                    out[start + k, j] = (qs - logc_t) / (panel.sigma[r] * np.sqrt(h))
        return out, np.zeros((len(rows), len(panel.horizons)), dtype=np.float32)
