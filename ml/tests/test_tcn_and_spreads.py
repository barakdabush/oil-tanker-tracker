import numpy as np
import onnxruntime as ort
import torch

from ml.export import model_to_onnx_bytes
from ml.tcn_model import DilatedTCNForecaster
from ml.tft_model import TFTConfig


def test_tcn_monotone_and_onnx_parity():
    torch.manual_seed(0)
    cfg = TFTConfig(n_channels=12, n_assets=3, n_horizons=5, d_model=24, n_layers=2, dropout=0.1)
    model = DilatedTCNForecaster(cfg).eval()
    raw = model_to_onnx_bytes(model, lookback=30)
    sess = ort.InferenceSession(raw, providers=["CPUExecutionProvider"])
    for bs in (1, 5):
        x = torch.randn(bs, 30, 12)
        m = torch.ones(bs, 30, 12)
        a = torch.randint(0, 3, (bs,), dtype=torch.long)
        with torch.no_grad():
            qt, rvt, tbt = model(x, m, a)
            tbt = torch.softmax(tbt, dim=-1)
        assert (qt[..., 1:] >= qt[..., :-1] - 1e-6).all()
        qo, rvo, tbo = sess.run(None, {"x": x.numpy(), "m": m.numpy(), "asset": a.numpy()})
        assert np.allclose(qt.numpy(), qo, atol=1e-4)
        assert np.allclose(rvt.numpy(), rvo, atol=1e-4)
        assert np.allclose(tbt.numpy(), tbo, atol=1e-4)
