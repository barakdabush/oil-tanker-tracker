"""ONNX parity: exported graph must match PyTorch within tolerance, incl. dynamic batch and masks."""

import numpy as np
import pytest
import torch

ort = pytest.importorskip("onnxruntime")
pytest.importorskip("onnx")

from ml.export import _InferenceWrapper, model_to_onnx_bytes  # noqa: E402
from ml.tft_model import DeepOilForecaster, TFTConfig  # noqa: E402


def test_onnx_matches_torch_and_supports_dynamic_batch():
    torch.manual_seed(0)
    L, C = 40, 14
    model = DeepOilForecaster(TFTConfig(n_channels=C, n_assets=5, n_horizons=5, d_model=32, dropout=0.0)).eval()
    sess = ort.InferenceSession(model_to_onnx_bytes(model, L), providers=["CPUExecutionProvider"])
    wrap = _InferenceWrapper(model).eval()
    for B in (1, 7):  # export used batch=2; both must work
        x = torch.randn(B, L, C)
        m = (torch.rand(B, L, C) > 0.2).float()
        x = x * m
        a = torch.randint(0, 5, (B,))
        with torch.no_grad():
            tq, trv, ttb = wrap(x, m, a)
        oq, orv, otb = sess.run(None, {"x": x.numpy(), "m": m.numpy(), "asset": a.numpy()})
        np.testing.assert_allclose(oq, tq.numpy(), atol=1e-4)
        np.testing.assert_allclose(orv, trv.numpy(), atol=1e-4)
        np.testing.assert_allclose(otb, ttb.numpy(), atol=1e-4)
        assert (oq[..., 1:] >= oq[..., :-1]).all()
