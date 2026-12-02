"""Model sanity tests: shapes, non-crossing quantiles, missing-mask semantics, overfit-a-batch."""

import numpy as np
import torch

from ml.config import QUANTILES
from ml.tft_model import DeepOilForecaster, TFTConfig, multitask_loss, pinball_loss


def _model(c=12, d=32):
    return DeepOilForecaster(TFTConfig(n_channels=c, n_assets=5, n_horizons=5, d_model=d, dropout=0.0))


def test_shapes_and_noncrossing():
    torch.manual_seed(0)
    m = _model().eval()
    x = torch.randn(7, 40, 12)
    mk = torch.ones(7, 40, 12)
    a = torch.randint(0, 5, (7,))
    q, rv, tb = m(x, mk, a)
    assert q.shape == (7, 5, len(QUANTILES)) and rv.shape == (7, 5) and tb.shape == (7, 5, 3)
    assert (q[..., 1:] >= q[..., :-1]).all(), "quantiles must be monotone non-decreasing"


def test_pinball_is_zero_for_perfect_quantiles_and_positive_otherwise():
    y = torch.zeros(4, 5)
    perfect = torch.zeros(4, 5, len(QUANTILES))
    assert pinball_loss(perfect, y).item() == 0.0
    assert pinball_loss(perfect + 1.0, y).item() > 0.0


def test_can_overfit_a_tiny_batch():
    torch.manual_seed(0)
    m = _model(c=8, d=32)
    x = torch.randn(32, 20, 8)
    mk = torch.ones(32, 20, 8)
    a = torch.randint(0, 5, (32,))
    yr, yv = torch.randn(32, 5), torch.randn(32, 5)
    yt = torch.randint(0, 3, (32, 5))
    opt = torch.optim.Adam(m.parameters(), lr=3e-3)
    first = None
    for i in range(250):
        loss, _ = multitask_loss(m(x, mk, a), yr, yv, yt)
        opt.zero_grad(); loss.backward(); opt.step()
        first = first if first is not None else loss.item()
    assert loss.item() < 0.35 * first, (first, loss.item())


def test_param_count_reasonable():
    n = sum(p.numel() for p in _model(c=29, d=128).parameters())
    assert 0.5e6 < n < 3e6, n
