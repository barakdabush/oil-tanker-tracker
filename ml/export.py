"""Export trained seeds to ONNX and (optionally) persist an ensemble bundle in ``ml_model_artifacts``.

Bundle (gzip+pickle) = {"onnx": [bytes per seed], "meta": {...channels/assets/horizons/lookback/cutoff...}}
stored as model_type="deep_quantile", horizon="multi", symbol="POOL".
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import pickle
from pathlib import Path

import numpy as np
import torch

from ml.tft_model import DeepOilForecaster, TFTConfig


class _InferenceWrapper(torch.nn.Module):
    """x, m, asset -> (quantiles, log-RV ratio, triple-barrier probabilities)."""

    def __init__(self, model: DeepOilForecaster):
        super().__init__()
        self.model = model

    def forward(self, x, m, asset):
        q, rv, tb = self.model(x, m, asset)
        return q, rv, torch.softmax(tb, dim=-1)


def model_to_onnx_bytes(model: DeepOilForecaster, lookback: int, opset: int = 17) -> bytes:
    model = model.eval().cpu()
    wrapper = _InferenceWrapper(model).eval()
    c = model.cfg.n_channels
    x, m = torch.randn(2, lookback, c), torch.ones(2, lookback, c)
    a = torch.zeros(2, dtype=torch.long)
    buf = io.BytesIO()
    kwargs = dict(
        input_names=["x", "m", "asset"],
        output_names=["quantiles", "rv", "tb_probs"],
        dynamic_axes={k: {0: "batch"} for k in ("x", "m", "asset", "quantiles", "rv", "tb_probs")},
        opset_version=opset,
    )
    try:
        torch.onnx.export(wrapper, (x, m, a), buf, dynamo=False, **kwargs)
    except TypeError:  # older torch without the dynamo kwarg
        torch.onnx.export(wrapper, (x, m, a), buf, **kwargs)
    return buf.getvalue()


def load_seed(path: Path) -> tuple[torch.nn.Module, dict]:
    from ml.tcn_model import DilatedTCNForecaster

    ck = torch.load(path, map_location="cpu", weights_only=False)
    arch = ck.get("arch") or ("tcn" if path.name.startswith("tcn_") else "tft")
    cls = DilatedTCNForecaster if arch == "tcn" else DeepOilForecaster
    model = cls(TFTConfig(**ck["cfg"]))
    model.load_state_dict(ck["state"])
    return model.eval(), ck


def build_bundle(run_dir: Path, metrics: dict | None = None) -> tuple[bytes, dict]:
    seeds = sorted(run_dir.glob("tft_seed*.pt")) + sorted(run_dir.glob("tcn_seed*.pt"))
    if not seeds:
        raise SystemExit(f"no tft_seed*.pt or tcn_seed*.pt in {run_dir}")
    onnx_blobs, meta = [], {}
    for p in seeds:
        model, ck = load_seed(p)
        onnx_blobs.append(model_to_onnx_bytes(model, ck["lookback"]))
        meta = {k: ck[k] for k in ("cfg", "channels", "assets", "horizons", "lookback", "data_cutoff")}
    meta["n_seeds"] = len(seeds)
    meta["metrics"] = metrics or {}
    bs_path = run_dir / "band_scales.json"
    if bs_path.is_file():
        bs_data = json.loads(bs_path.read_text())
        if isinstance(bs_data.get("band_scales"), list):
            meta["band_scales"] = [float(x) for x in bs_data["band_scales"]]
    blob = gzip.compress(pickle.dumps({"onnx": onnx_blobs, "meta": meta}, protocol=pickle.HIGHEST_PROTOCOL), 6)
    return blob, meta


def upsert_to_db(dsn: str, blob: bytes, meta: dict, train_samples: int = 0) -> None:
    import psycopg2
    from psycopg2.extras import Json

    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ml_model_artifacts
                (symbol, model_type, horizon, trained_at, data_cutoff_date, train_samples, metrics_json, model_blob)
            VALUES ('POOL', 'deep_quantile', 'multi', NOW(), %s, %s, %s, %s)
            ON CONFLICT ON CONSTRAINT uq_ml_model_artifact_key DO UPDATE SET
                trained_at = NOW(), data_cutoff_date = EXCLUDED.data_cutoff_date,
                train_samples = EXCLUDED.train_samples, metrics_json = EXCLUDED.metrics_json,
                model_blob = EXCLUDED.model_blob
            """,
            (meta.get("data_cutoff"), train_samples, Json({k: v for k, v in meta.items() if k != "channels"}),
             psycopg2.Binary(blob)),
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default="ml/runs/final")
    ap.add_argument("--leaderboard", default=None, help="leaderboard.json to embed as metrics")
    ap.add_argument("--out", default=None)
    ap.add_argument("--to-db", action="store_true")
    ap.add_argument("--db-dsn", default=None)
    args = ap.parse_args()
    metrics = None
    if args.leaderboard:
        lb = json.loads(Path(args.leaderboard).read_text())
        metrics = lb.get("pooled", {}).get(lb.get("primary", "tft"))
    blob, meta = build_bundle(Path(args.run_dir), metrics)
    out = Path(args.out or Path(args.run_dir) / "deep_quantile_bundle.pkl.gz")
    out.write_bytes(blob)
    print(f"wrote {out} ({len(blob) / 1e6:.2f} MB, {meta['n_seeds']} seeds)")
    if args.to_db:
        upsert_to_db(args.db_dsn, blob, meta)
        print("upserted into ml_model_artifacts (POOL/deep_quantile/multi)")


if __name__ == "__main__":
    main()
