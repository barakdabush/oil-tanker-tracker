"""Pydantic schemas for the Unified Bottom-Line Oil Price Predictor API."""

from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class ForecastPillar(BaseModel):
    key: str
    label: str
    score: Optional[float] = None  # -100 (strongly bearish) .. +100 (strongly bullish), None when withheld
    weight: float  # 0..1
    direction: str  # "bullish" | "bearish" | "neutral" | "withheld"
    summary: str
    metrics: list[str] = []


class ForecastDriver(BaseModel):
    source_type: str  # "news" | "chokepoint" | "dark_fleet" | "market"
    title: str
    impact_direction: str  # "bullish" | "bearish" | "neutral" | "withheld"
    expected_move_pct: Optional[float] = None
    horizon: Optional[str] = None
    confidence_pct: Optional[float] = None
    detail: str


class VolatilityAlertSignal(BaseModel):
    threshold_pct: Optional[float] = None
    live_prob_pct: Optional[float] = None
    alert_state: str = "Moderate"  # "High Volatility Alert" | "Moderate" | "Calm Regime"
    indep_accuracy_pct: Optional[float] = None
    indep_samples: int = 0
    hc_accuracy_pct: Optional[float] = None
    hc_samples: int = 0
    tier1_accuracy_pct: Optional[float] = None
    tier1_samples: int = 0
    tier1_p_value: Optional[float] = None
    roc_auc: Optional[float] = None
    trained_at: Optional[datetime] = None
    explanation: str = ""


class SupplyShockSpikeSignal(BaseModel):
    threshold_pct: Optional[float] = None
    live_spike_prob_pct: Optional[float] = None
    alert_state: str = "Normal"  # "Spike Risk Elevated" | "Normal"
    base_rate_pct: Optional[float] = None
    alert_precision_pct: Optional[float] = None
    alert_samples: int = 0
    lift_x: Optional[float] = None
    indep_p_value: Optional[float] = None
    roc_auc: Optional[float] = None
    trained_at: Optional[datetime] = None
    explanation: str = ""


class HorizonForecast(BaseModel):
    horizon: str  # "3d" | "5d" | "7d"
    verdict: str  # "Strong Bullish" | "Bullish" | "Neutral" | "Bearish" | "Strong Bearish"
    direction: str  # "bullish" | "bearish" | "neutral"
    predicted_return_pct: float
    predicted_price_usd: Optional[float] = None
    price_low_usd: Optional[float] = None
    price_high_usd: Optional[float] = None
    confidence_pct: float
    pillar_return_pct: float
    ml_return_pct: Optional[float] = None
    ml_weight: float = 0.0
    backtest_hit_rate_pct: Optional[float] = None
    backtest_mae_pct: Optional[float] = None
    backtest_samples: int = 0
    high_conviction_hit_rate_pct: Optional[float] = None
    high_conviction_samples: int = 0
    indep_hit_rate_pct: Optional[float] = None
    indep_samples: int = 0
    indep_p_value: Optional[float] = None
    up_wave_prob_pct: Optional[float] = None
    down_wave_prob_pct: Optional[float] = None
    range_prob_pct: Optional[float] = None
    wave_state: str = "Range-Bound"  # "Bullish Wave" | "Bearish Wave" | "Range-Bound"
    model_name: str = "4-Pillar + HAR-OVX-ML"
    volatility_alert: Optional[VolatilityAlertSignal] = None
    spike_radar: Optional[SupplyShockSpikeSignal] = None


class DeepHorizonForecast(BaseModel):
    horizon: str  # "1d" | "3d" | "5d" | "7d" | "10d"
    days: int
    direction: str  # "bullish" | "bearish" | "neutral"
    conviction: str  # "High" | "Medium" | "Low"
    predicted_return_pct: float
    predicted_price_usd: float
    band70_low_usd: float
    band70_high_usd: float
    band90_low_usd: float
    band90_high_usd: float
    band70_low_pct: float
    band70_high_pct: float
    expected_vol_pct: float
    prob_up_pct: float
    prob_range_pct: float
    prob_down_pct: float


class DeepModelForecast(BaseModel):
    model_name: str = "HAR-TFT + HAR-TCN Ensemble"
    symbol: str
    as_of_date: date
    current_price_usd: float
    daily_vol_pct: float
    n_models: int
    data_cutoff: Optional[str] = None
    horizons: dict[str, DeepHorizonForecast]
    backtest_summary: dict = Field(default_factory=dict)


class ModelGate(BaseModel):
    """Result of the validation gate for one forecast model."""

    status: str  # "passed" | "failed" | "unvalidated"
    show: bool
    reasons: list[str] = []
    metrics: dict[str, Optional[float]] = {}
    limits: dict[str, Any] = {}
    validated_at: Optional[str] = None


class BottomLineForecastResponse(BaseModel):
    symbol: str
    symbol_label: str
    as_of: datetime
    current_price_usd: Optional[float] = None
    price_date: Optional[date] = None
    daily_vol_pct: float
    composite_score: Optional[float] = None  # -100 .. +100, None when the forecast is withheld
    primary_horizon: str = "3d"
    verdict: str
    direction: str
    headline_summary: str
    horizons: dict[str, HorizonForecast]
    pillars: list[ForecastPillar]
    top_drivers: list[ForecastDriver]
    active_news_count_48h: int = 0
    analog_memory_size: int = 0
    latest_briefing_bias: Optional[str] = None
    latest_briefing_summary: Optional[str] = None
    deep_model: Optional[DeepModelForecast] = None
    forecast_withheld: bool = False
    withheld_reason: Optional[str] = None
    model_gates: dict[str, ModelGate] = {}


class ReplayPricePoint(BaseModel):
    date: date
    price_usd: float


class ReplayFeatureHorizonPoint(BaseModel):
    horizon: str  # "3d" | "5d" | "7d"
    days: int
    target_date: date
    predicted_return_pct: float
    predicted_price_usd: float
    band_low_usd: Optional[float] = None
    band_high_usd: Optional[float] = None
    actual_price_usd: Optional[float] = None
    actual_return_pct: Optional[float] = None
    abs_error_pct: Optional[float] = None
    abs_error_usd: Optional[float] = None
    direction_correct: Optional[bool] = None


class ReplayFeatureSeries(BaseModel):
    key: str  # "combined" | "news_analogs" | "chokepoint_flow" | "dark_fleet_supply" | "market_macro"
    label: str
    score: float  # -100..+100
    weight: float
    has_data: bool = True
    data_note: Optional[str] = None
    points: list[ReplayFeatureHorizonPoint]
    matured_horizons: int = 0
    direction_hits: int = 0
    avg_abs_error_pct: Optional[float] = None
    avg_abs_error_usd: Optional[float] = None
    is_winner: bool = False


class ForecastReplayResponse(BaseModel):
    symbol: str
    symbol_label: str
    anchor_date: date
    anchor_price_usd: float
    latest_actual_date: date
    is_live: bool
    daily_vol_pct: float
    actual_prices: list[ReplayPricePoint]
    selectable_dates: list[date]
    features: list[ReplayFeatureSeries]
    winner_key: Optional[str] = None
    winner_label: Optional[str] = None
