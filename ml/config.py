"""Central configuration for the deep oil forecaster."""

from __future__ import annotations

# Forecast horizons in trading days. Covers the new (1/3/5/10) and current UI (3/5/7) horizons.
HORIZONS: tuple[int, ...] = (1, 3, 5, 7, 10)
MAX_HORIZON = max(HORIZONS)

# Quantile levels for the primary head. Index 3 (0.5) is the median.
QUANTILES: tuple[float, ...] = (0.05, 0.15, 0.25, 0.50, 0.75, 0.85, 0.95)
MEDIAN_IDX = QUANTILES.index(0.50)

# Pooled forecast targets (energy complex); covariates are inputs only.
ASSETS: tuple[str, ...] = ("BZ=F", "CL=F", "RB=F", "HO=F", "NG=F")
COVARIATES: tuple[str, ...] = (
    "DX-Y.NYB", "^VIX", "^OVX", "FRO", "STNG", "XLE", "HG=F", "FXI", "^TNX",
    "USO", "USL", "DBO", "BNO", "GC=F", "CAD=X", "NOK=X", "HYG", "VLO",
)

LOOKBACK = 120          # trading days of raw history fed to the encoder
EWMA_LAMBDA = 0.94      # RiskMetrics decay for the volatility normalizer
MIN_HISTORY = 30        # days before sigma_t is considered valid

# Release lags (calendar days) applied to weekly / lagged sources so a value is only
# visible AFTER it was publicly available. Deliberately conservative.
RELEASE_LAG_DAYS = {
    "cftc": 4,       # COT as-of Tuesday, published Friday (+3); +1 safety
    "eia": 6,        # EIA WPSR for week ending Friday, published following Wednesday (+5); +1 safety
    "portwatch": 7,  # IMF PortWatch updates weekly with multi-day lag
}

# Triple-barrier width in units of sigma_t * sqrt(h).
BARRIER_K = 1.0

# Multi-task loss weights (tuned on validation folds only).
LOSS_W_RV = 1.0
LOSS_W_TB = 0.3
