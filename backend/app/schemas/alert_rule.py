"""Pydantic schemas for alert rules and the alerts they raise."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

AlertMetric = Literal["port_wait_hours", "port_waiting_ships", "chokepoint_transits", "brent_price"]
AlertDirection = Literal["up", "down", "any"]
AlertUnit = Literal["absolute", "percent"]


class AlertRuleCreate(BaseModel):
    metric: AlertMetric
    target_id: Optional[int] = None
    direction: AlertDirection = "any"
    threshold: float = Field(gt=0, le=10_000, allow_inf_nan=False)
    unit: AlertUnit = "absolute"


class AlertRuleUpdate(BaseModel):
    threshold: Optional[float] = Field(None, gt=0, le=10_000, allow_inf_nan=False)
    enabled: Optional[bool] = None


class AlertRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    metric: AlertMetric
    target_id: Optional[int] = None
    target_name: Optional[str] = None
    direction: AlertDirection
    threshold: float
    unit: AlertUnit
    enabled: bool


class TriggeredAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rule_id: int
    metric: AlertMetric
    target_id: int
    target_name: str
    current_value: float
    baseline_value: float
    started_at: datetime
    resolved_at: Optional[datetime] = None
