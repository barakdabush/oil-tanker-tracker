"""Pydantic schemas for the AI Agent Intelligence & Briefings API."""

from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class AgentAnalyticsContext(BaseModel):
    total_vessels: int = 0
    in_transit: int = 0
    at_port: int = 0  # at a berth
    waiting: int = 0  # at anchor near a port
    stopped_at_sea: int = 0
    out_of_range: int = 0  # silent where we rarely hear ships
    currently_dark: int = 0  # possibly AIS off: went silent while sailing where we hear ships
    silent_unclear: int = 0  # silent in port, at anchor or for a reason that we do not know
    ongoing_sts: int = 0
    cargo_events_24h: int = 0
    daily_volume_barrels: float = 0.0
    chokepoint_transits_24h: dict[str, int] = Field(default_factory=dict)


class AgentPriceSummary(BaseModel):
    latest_date: Optional[date] = None
    brent_usd: Optional[float] = None
    wti_usd: Optional[float] = None
    brent_change_1d_pct: Optional[float] = None
    brent_change_7d_pct: Optional[float] = None
    wti_change_1d_pct: Optional[float] = None
    wti_change_7d_pct: Optional[float] = None


class AgentMarketIntelContext(BaseModel):
    prices: AgentPriceSummary = Field(default_factory=AgentPriceSummary)
    latest_snapshot_date: Optional[date] = None
    latest_snapshot: dict[str, Any] = Field(default_factory=dict)
    strait_risk_latest: dict[str, Any] = Field(default_factory=dict)
    recent_7d_averages: dict[str, Optional[float]] = Field(default_factory=dict)


class AgentNewsEventDigest(BaseModel):
    id: int
    headline: str
    event_type: str
    event_type_label: str
    chokepoints: list[str] = Field(default_factory=list)
    first_seen_at: datetime
    prior_rank_score: float
    effective_direction: float
    distinct_sources: int
    max_source_tier: int
    brent_ret_1h_pct: Optional[float] = None
    brent_ret_4h_pct: Optional[float] = None
    brent_ret_24h_pct: Optional[float] = None
    brent_ret_3d_pct: Optional[float] = None
    brent_ret_7d_pct: Optional[float] = None
    llm_rationale: Optional[str] = None


class AgentNewsIntelContext(BaseModel):
    events_24h: int = 0
    high_impact_events_24h: int = 0
    net_pressure_24h: float = 0.0
    pressure_label: str = "No headlines"
    top_events: list[AgentNewsEventDigest] = Field(default_factory=list)
    impact_matrix_brent: list[dict[str, Any]] = Field(default_factory=list)


class AgentSpikeOutlook(BaseModel):
    """Chance of a big Brent move, up or down, in one session. The only forecast that beat a simple guess."""

    session_date: date
    big_move_from_pct: float
    chance_pct: float
    simple_guess_pct: float  # The usual share of sessions with such a move
    backtest_sessions: int
    better_than_simple_guess_pct: float


# Raise it when briefings made from the older context may no longer be shown.
# 2: without price forecasts that never beat a simple guess
BRIEFING_CONTEXT_VERSION = 2


class AgentIntelContextResponse(BaseModel):
    """Compact fleet, market and news figures for AI agents, without price forecasts except ``spike_outlook``."""

    generated_at: datetime
    context_version: int = BRIEFING_CONTEXT_VERSION
    window_days: int
    spike_outlook: Optional[AgentSpikeOutlook] = None
    analytics: AgentAnalyticsContext
    market_intel: AgentMarketIntelContext
    news_intel: AgentNewsIntelContext


class BriefingCreateRequest(BaseModel):
    window_days: int = Field(14, ge=1, le=365)
    model_used: Optional[str] = None
    executive_summary: str = Field(..., min_length=10, max_length=4000)
    key_points: list[str] = Field(default_factory=list)
    watch_items: list[str] = Field(default_factory=list)
    full_markdown: Optional[str] = None
    context_snapshot: Optional[dict[str, Any]] = None


class BriefingResponse(BaseModel):
    id: int
    window_days: int
    model_used: Optional[str] = None
    executive_summary: str
    key_points: list[str] = Field(default_factory=list)
    watch_items: list[str] = Field(default_factory=list)
    full_markdown: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}
