"""Alert rules API: reading is open, changing rules needs ADMIN_DEBUG_TOKEN."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db
from app.models import AlertRule, Chokepoint, Port, TriggeredAlert
from app.schemas.alert_rule import (
    AlertRuleCreate,
    AlertRuleResponse,
    AlertRuleUpdate,
    TriggeredAlertResponse,
)
from app.services.alert_rule_evaluator import evaluate_rule
from app.utils.alert_rules import METRIC_SPECS

router = APIRouter()

_TARGET_MODELS = {"port": Port, "chokepoint": Chokepoint}


async def _target_name(db: AsyncSession, metric: str, target_id: Optional[int]) -> Optional[str]:
    model = _TARGET_MODELS.get(METRIC_SPECS[metric].target_kind)
    if model is None or target_id is None:
        return None
    return (await db.execute(select(model.name).where(model.id == target_id))).scalar_one_or_none()


async def _rule_response(db: AsyncSession, rule: AlertRule) -> AlertRuleResponse:
    response = AlertRuleResponse.model_validate(rule)
    response.target_name = await _target_name(db, rule.metric, rule.target_id)
    return response


async def _get_rule(db: AsyncSession, rule_id: int) -> AlertRule:
    rule = await db.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Alert rule not found")
    return rule


@router.get("/rules", response_model=list[AlertRuleResponse])
async def list_alert_rules(db: AsyncSession = Depends(get_db)):
    rules = (await db.execute(select(AlertRule).order_by(AlertRule.id))).scalars().all()
    return [await _rule_response(db, rule) for rule in rules]


@router.post(
    "/rules", response_model=AlertRuleResponse, status_code=201, dependencies=[Depends(require_debug_token)]
)
async def create_alert_rule(payload: AlertRuleCreate, db: AsyncSession = Depends(get_db)):
    """Add a rule and check it right away."""
    if payload.target_id is not None and await _target_name(db, payload.metric, payload.target_id) is None:
        raise HTTPException(status_code=422, detail="Unknown port or chokepoint for this metric")
    rule = AlertRule(**payload.model_dump(), enabled=True)
    db.add(rule)
    await db.flush()
    await evaluate_rule(db, rule)
    response = await _rule_response(db, rule)
    # Commit before responding: the page reloads the alerts as soon as it gets the answer
    await db.commit()
    return response


@router.patch("/rules/{rule_id}", response_model=AlertRuleResponse, dependencies=[Depends(require_debug_token)])
async def update_alert_rule(rule_id: int, payload: AlertRuleUpdate, db: AsyncSession = Depends(get_db)):
    """Change the threshold, or pause and resume a rule."""
    rule = await _get_rule(db, rule_id)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(rule, field, value)
    await evaluate_rule(db, rule)
    response = await _rule_response(db, rule)
    await db.commit()
    return response


@router.delete("/rules/{rule_id}", status_code=204, dependencies=[Depends(require_debug_token)])
async def delete_alert_rule(rule_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a rule with the alerts it raised."""
    await db.delete(await _get_rule(db, rule_id))
    await db.commit()


@router.get("/triggered", response_model=list[TriggeredAlertResponse])
async def list_triggered_alerts(
    days: int = Query(7, ge=0, le=90, description="Also list alerts that ended in the last N days (0: only open ones)"),
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Open alerts first, then recently ended ones."""
    ended_since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = await db.execute(
        select(TriggeredAlert, AlertRule.metric)
        .join(AlertRule, AlertRule.id == TriggeredAlert.rule_id)
        .where(or_(TriggeredAlert.resolved_at.is_(None), TriggeredAlert.resolved_at >= ended_since))
        .order_by(TriggeredAlert.resolved_at.desc().nulls_first(), TriggeredAlert.started_at.desc())
        .limit(limit)
    )
    return [
        TriggeredAlertResponse(
            metric=metric,
            **{f: getattr(alert, f) for f in TriggeredAlertResponse.model_fields if f != "metric"},
        )
        for alert, metric in rows
    ]
