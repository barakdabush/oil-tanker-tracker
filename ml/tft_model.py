"""TFT-style multi-task network in plain PyTorch (ONNX-exportable).

Components (after Lim et al., 2021, simplified):
  * per-channel embeddings with an explicit missing-value embedding (value, mask)
  * Variable Selection Network: softmax weights over channels per timestep (interpretable)
  * static asset embedding conditioning the selection network + LSTM initial state
  * LSTM encoder with gated residual, then interpretable multi-head attention from the last step
  * heads: monotone multi-quantile returns, forward log-RV ratio, triple-barrier logits
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F

from ml.config import LOSS_W_RV, LOSS_W_TB, MEDIAN_IDX, QUANTILES


@dataclass
class TFTConfig:
    n_channels: int
    n_assets: int
    n_horizons: int
    n_quantiles: int = len(QUANTILES)
    d_model: int = 128
    n_layers: int = 2
    n_heads: int = 4
    dropout: float = 0.2

    def to_dict(self) -> dict:
        return asdict(self)


class GLU(nn.Module):
    def __init__(self, d_in: int, d_out: int):
        super().__init__()
        self.fc = nn.Linear(d_in, d_out * 2)

    def forward(self, x):
        return F.glu(self.fc(x), dim=-1)


class GRN(nn.Module):
    """Gated Residual Network: LN(skip(x) + GLU(W2 ELU(W1 x [+ W_c c])))."""

    def __init__(self, d_in: int, d_hidden: int, d_out: int, dropout: float = 0.1, d_ctx: int = 0):
        super().__init__()
        self.fc1 = nn.Linear(d_in, d_hidden)
        self.ctx = nn.Linear(d_ctx, d_hidden, bias=False) if d_ctx else None
        self.fc2 = nn.Linear(d_hidden, d_hidden)
        self.drop = nn.Dropout(dropout)
        self.glu = GLU(d_hidden, d_out)
        self.skip = nn.Linear(d_in, d_out) if d_in != d_out else nn.Identity()
        self.norm = nn.LayerNorm(d_out)

    def forward(self, x, ctx=None):
        h = self.fc1(x)
        if self.ctx is not None and ctx is not None:
            h = h + self.ctx(ctx)
        h = self.fc2(F.elu(h))
        return self.norm(self.skip(x) + self.glu(self.drop(h)))


class VariableSelection(nn.Module):
    def __init__(self, n_channels: int, d_model: int, d_ctx: int, dropout: float):
        super().__init__()
        self.w = nn.Parameter(torch.randn(n_channels, d_model) * 0.1)
        self.b = nn.Parameter(torch.zeros(n_channels, d_model))
        self.missing = nn.Parameter(torch.randn(n_channels, d_model) * 0.1)
        self.select = GRN(2 * n_channels, d_model, n_channels, dropout, d_ctx=d_ctx)
        self.post = GRN(d_model, d_model, d_model, dropout)

    def forward(self, x, m, ctx):
        # x, m: (B, L, C); ctx: (B, 1, d_ctx)
        weights = torch.softmax(self.select(torch.cat([x, m], dim=-1), ctx), dim=-1)  # (B, L, C)
        # sum_c w_c * [ m_c*(x_c*W_c + b_c) + (1-m_c)*missing_c ]  without a (B, L, C, d) tensor
        mixed = (
            torch.einsum("blc,cd->bld", weights * x * m, self.w)
            + torch.einsum("blc,cd->bld", weights * m, self.b)
            + torch.einsum("blc,cd->bld", weights * (1.0 - m), self.missing)
        )
        return self.post(mixed), weights


class DeepOilForecaster(nn.Module):
    def __init__(self, cfg: TFTConfig):
        super().__init__()
        self.cfg = cfg
        d = cfg.d_model
        self.asset_emb = nn.Embedding(cfg.n_assets, d)
        self.vsn = VariableSelection(cfg.n_channels, d, d, cfg.dropout)
        self.lstm = nn.LSTM(d, d, num_layers=cfg.n_layers, batch_first=True,
                            dropout=cfg.dropout if cfg.n_layers > 1 else 0.0)
        self.init_h = nn.Linear(d, d * cfg.n_layers)
        self.init_c = nn.Linear(d, d * cfg.n_layers)
        self.post_lstm = GLU(d, d)
        self.post_lstm_norm = nn.LayerNorm(d)
        self.attn = nn.MultiheadAttention(d, cfg.n_heads, dropout=cfg.dropout, batch_first=True)
        self.post_attn = GLU(d, d)
        self.post_attn_norm = nn.LayerNorm(d)
        self.ff = GRN(d, d, d, cfg.dropout)
        self.channel_dropout = 0.12
        self.q_head = nn.Linear(d, cfg.n_horizons * cfg.n_quantiles)
        self.rv_head = nn.Linear(d, cfg.n_horizons)
        self.har_rv = nn.Linear(3, cfg.n_horizons)
        self.tb_head = nn.Linear(d, cfg.n_horizons * 3)

    def _monotone_quantiles(self, raw: torch.Tensor, scale: torch.Tensor) -> torch.Tensor:
        """Non-crossing quantiles: median free, others = median +/- scale * cumulative softplus increments."""
        nq, mid = self.cfg.n_quantiles, MEDIAN_IDX
        med = raw[..., mid : mid + 1]
        up = torch.cumsum(F.softplus(raw[..., mid + 1 :]), dim=-1) * scale + med
        dn_inc = F.softplus(raw[..., :mid]).flip(-1)                  # nearest-to-median first
        dn = (med - torch.cumsum(dn_inc, dim=-1) * scale).flip(-1)
        return torch.cat([dn, med, up], dim=-1)

    def forward(self, x, m, asset, return_weights: bool = False):
        B = x.shape[0]
        if self.training and self.channel_dropout > 0.0 and x.shape[-1] > 3:
            keep = (torch.rand(B, 1, x.shape[-1] - 3, device=x.device) >= self.channel_dropout).to(x.dtype)
            x = torch.cat([x[:, :, :3], x[:, :, 3:] * keep], dim=-1)
            m = torch.cat([m[:, :, :3], m[:, :, 3:] * keep], dim=-1)
        d, nl = self.cfg.d_model, self.cfg.n_layers
        static = self.asset_emb(asset)                                # (B, d)
        h, w = self.vsn(x, m, static.unsqueeze(1))                    # (B, L, d)
        h0 = self.init_h(static).view(B, nl, d).transpose(0, 1).contiguous()
        c0 = self.init_c(static).view(B, nl, d).transpose(0, 1).contiguous()
        enc, _ = self.lstm(h, (h0, c0))
        enc = self.post_lstm_norm(h + self.post_lstm(enc))
        q_last = enc[:, -1:, :]
        att, att_w = self.attn(q_last, enc, enc, need_weights=return_weights, average_attn_weights=True)
        z = self.post_attn_norm(q_last + self.post_attn(att))
        z = self.ff(z).squeeze(1)                                     # (B, d)
        nH, nq = self.cfg.n_horizons, self.cfg.n_quantiles
        har = x[:, -1, :3] * m[:, -1, :3]                             # (B, 3) causal HAR ratios
        rv = self.rv_head(z) + self.har_rv(har)                       # (B, nH)
        scale = torch.exp(0.5 * rv.clamp(-3.0, 3.0)).unsqueeze(-1)    # (B, nH, 1)
        quant = self._monotone_quantiles(self.q_head(z).view(B, nH, nq), scale)
        tb = self.tb_head(z).view(B, nH, 3)
        if return_weights:
            return quant, rv, tb, w, att_w
        return quant, rv, tb


def pinball_loss(pred_q: torch.Tensor, y: torch.Tensor) -> torch.Tensor:
    """pred_q: (B, H, Q), y: (B, H) -> mean pinball loss."""
    tau = torch.tensor(QUANTILES, dtype=pred_q.dtype, device=pred_q.device).view(1, 1, -1)
    diff = y.unsqueeze(-1) - pred_q
    return torch.maximum(tau * diff, (tau - 1.0) * diff).mean()


def multitask_loss(outputs, y_ret, y_rv, y_tb, w_rv: float = LOSS_W_RV, w_tb: float = LOSS_W_TB):
    quant, rv, tb = outputs
    l_q = pinball_loss(quant, y_ret)
    l_rv = F.mse_loss(rv, y_rv.clamp(-6, 6))
    l_tb = F.cross_entropy(tb.reshape(-1, 3), y_tb.reshape(-1), ignore_index=-1)
    return l_q + w_rv * l_rv + w_tb * l_tb, {"pinball": l_q.item(), "rv": l_rv.item(), "tb": l_tb.item()}
