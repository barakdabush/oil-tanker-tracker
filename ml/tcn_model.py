"""Causal Dilated Temporal ConvNet (HAR-TCN) forecaster for heterogeneous ensembling with HAR-TFT.

Uses multi-scale causal dilated convolutions (dilations 1, 2, 4, 8, 16, 32 -> receptive field > 120d)
with gated residual blocks, channel dropout, asset conditioning, and the same HAR volatility
skip-connection + heteroskedastic monotone quantile head as ``DeepOilForecaster``.
"""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from ml.config import MEDIAN_IDX
from ml.tft_model import TFTConfig


class _CausalResBlock(nn.Module):
    """Gated causal dilated 1D conv block (WaveNet / ModernTCN style)."""

    def __init__(self, d: int, kernel_size: int, dilation: int, dropout: float):
        super().__init__()
        self.pad = (kernel_size - 1) * dilation
        self.conv = nn.Conv1d(d, 2 * d, kernel_size, dilation=dilation)
        self.proj = nn.Conv1d(d, d, 1)
        self.drop = nn.Dropout(dropout)
        self.norm = nn.LayerNorm(d)

    def forward(self, h: torch.Tensor) -> torch.Tensor:
        # h: (B, L, d)
        x = h.transpose(1, 2)                                   # (B, d, L)
        x = F.pad(x, (self.pad, 0))                             # strictly causal left pad
        a, b = self.conv(x).chunk(2, dim=1)
        y = self.proj(self.drop(torch.tanh(a) * torch.sigmoid(b))).transpose(1, 2)
        return self.norm(h + y)


class DilatedTCNForecaster(nn.Module):
    """Drop-in architectural peer to ``DeepOilForecaster`` with identical I/O signature."""

    def __init__(self, cfg: TFTConfig, channel_dropout: float = 0.12):
        super().__init__()
        self.cfg = cfg
        self.channel_dropout = channel_dropout
        d = cfg.d_model
        self.asset_emb = nn.Embedding(cfg.n_assets, d)
        self.in_proj = nn.Sequential(
            nn.Linear(2 * cfg.n_channels, d),
            nn.LayerNorm(d),
            nn.GELU(),
        )
        self.blocks = nn.ModuleList([
            _CausalResBlock(d, kernel_size=3, dilation=dil, dropout=cfg.dropout)
            for dil in (1, 2, 4, 8, 16, 32)
        ])
        self.pool_gate = nn.Linear(d, 1)
        self.head_ff = nn.Sequential(
            nn.Linear(2 * d, d),
            nn.LayerNorm(d),
            nn.GELU(),
            nn.Dropout(cfg.dropout),
        )
        self.q_head = nn.Linear(d, cfg.n_horizons * cfg.n_quantiles)
        self.rv_head = nn.Linear(d, cfg.n_horizons)
        self.har_rv = nn.Linear(3, cfg.n_horizons)
        self.tb_head = nn.Linear(d, cfg.n_horizons * 3)

    def _monotone_quantiles(self, raw: torch.Tensor, scale: torch.Tensor) -> torch.Tensor:
        mid = MEDIAN_IDX
        med = raw[..., mid : mid + 1]
        up = torch.cumsum(F.softplus(raw[..., mid + 1 :]), dim=-1) * scale + med
        dn_inc = F.softplus(raw[..., :mid]).flip(-1)
        dn = (med - torch.cumsum(dn_inc, dim=-1) * scale).flip(-1)
        return torch.cat([dn, med, up], dim=-1)

    def forward(self, x: torch.Tensor, m: torch.Tensor, asset: torch.Tensor):
        B = x.shape[0]
        if self.training and self.channel_dropout > 0.0 and x.shape[-1] > 3:
            keep = (torch.rand(B, 1, x.shape[-1] - 3, device=x.device) >= self.channel_dropout).to(x.dtype)
            x = torch.cat([x[:, :, :3], x[:, :, 3:] * keep], dim=-1)
            m = torch.cat([m[:, :, :3], m[:, :, 3:] * keep], dim=-1)

        static = self.asset_emb(asset)                          # (B, d)
        h = self.in_proj(torch.cat([x * m, m], dim=-1)) + static.unsqueeze(1)
        for blk in self.blocks:
            h = blk(h)

        # Combine last timestep + attention-weighted temporal summary
        att_w = torch.softmax(self.pool_gate(h), dim=1)         # (B, L, 1)
        pooled = (h * att_w).sum(dim=1)                         # (B, d)
        z = self.head_ff(torch.cat([h[:, -1, :], pooled], dim=-1))

        nH, nq = self.cfg.n_horizons, self.cfg.n_quantiles
        har = x[:, -1, :3] * m[:, -1, :3]
        rv = self.rv_head(z) + self.har_rv(har)
        scale = torch.exp(0.5 * rv.clamp(-3.0, 3.0)).unsqueeze(-1)
        quant = self._monotone_quantiles(self.q_head(z).view(B, nH, nq), scale)
        tb = self.tb_head(z).view(B, nH, 3)
        return quant, rv, tb
