"""Checks the alert rules and opens, refreshes or ends the alerts they raise."""

import asyncio
import logging
from collections.abc import Collection
from datetime import datetime, timedelta, timezone

from sqlalchemy import distinct, func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import AlertRule, TriggeredAlert
from app.services.alert_measurements import measure_metric
from app.types.alert_rules import Measurement
from app.utils.alert_rules import change_exceeds, measured_change

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
STARTUP_DELAY_SECONDS = 3 * 60
# An open alert whose target can no longer be measured is ended after this long
UNMEASURED_EXPIRY = timedelta(hours=24)


async def _open_alerts(db: AsyncSession, rule_id: int) -> dict[int, TriggeredAlert]:
    rows = await db.execute(
        select(TriggeredAlert).where(TriggeredAlert.rule_id == rule_id, TriggeredAlert.resolved_at.is_(None))
    )
    return {alert.target_id: alert for alert in rows.scalars()}


async def _open_alert(db: AsyncSession, rule: AlertRule, m: Measurement, now: datetime) -> None:
    await db.execute(
        pg_insert(TriggeredAlert)
        .values(
            rule_id=rule.id,
            target_id=m.target_id,
            target_name=m.target_name,
            current_value=m.current,
            baseline_value=m.baseline,
            started_at=now,
            last_measured_at=now,
        )
        # The API and the worker may evaluate the same rule at once
        .on_conflict_do_nothing(index_elements=["rule_id", "target_id"], index_where=text("resolved_at IS NULL"))
    )


async def count_open_alerts(db: AsyncSession, straits_counted: Collection[int]) -> int:
    """Open alerts of the rules. Two rules about the same thing count once, and so does a strait that the
    caller counts already."""
    about_a_counted_strait = (AlertRule.metric == "chokepoint_transits") & TriggeredAlert.target_id.in_(straits_counted)
    query = (
        select(func.count(distinct(tuple_(AlertRule.metric, TriggeredAlert.target_id))))
        .select_from(TriggeredAlert)
        .join(AlertRule, AlertRule.id == TriggeredAlert.rule_id)
        .where(TriggeredAlert.resolved_at.is_(None), ~about_a_counted_strait)
    )
    return (await db.execute(query)).scalar() or 0


async def apply_rule(db: AsyncSession, rule: AlertRule, measurements: list[Measurement], now: datetime) -> None:
    """Bring the rule's open alerts in line with the latest measurements."""
    open_alerts = await _open_alerts(db, rule.id)
    if not rule.enabled:
        for alert in open_alerts.values():
            alert.resolved_at = now
        return

    for m in measurements:
        if rule.target_id is not None and m.target_id != rule.target_id:
            continue
        change = measured_change(m, rule.metric, rule.unit)
        if change is None:
            continue
        alert = open_alerts.pop(m.target_id, None)
        exceeds = change_exceeds(change, rule.direction, rule.threshold, already_open=alert is not None)
        if alert is None:
            if exceeds:
                await _open_alert(db, rule, m, now)
            continue
        alert.last_measured_at = now
        if exceeds:
            alert.current_value, alert.baseline_value = m.current, m.baseline
        else:
            alert.resolved_at = now

    for unmeasured in open_alerts.values():
        if now - unmeasured.last_measured_at > UNMEASURED_EXPIRY:
            unmeasured.resolved_at = now


async def evaluate_rule(db: AsyncSession, rule: AlertRule) -> None:
    """Check one rule now, so a new or changed rule shows its alerts at once."""
    now = datetime.now(timezone.utc)
    measurements = await measure_metric(db, rule.metric, now) if rule.enabled else []
    await apply_rule(db, rule, measurements, now)


class AlertRuleEvaluator:
    async def run_periodic(self):
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.evaluate_all()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Alert rule evaluation error: {type(e).__name__}: {e}")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def evaluate_all(self) -> None:
        """Check every enabled rule, one metric at a time so one failing query does not stop the others."""
        async with async_session() as db:
            metrics = (await db.execute(select(AlertRule.metric).where(AlertRule.enabled).distinct())).scalars().all()
        for metric in metrics:
            try:
                await self._evaluate_metric(metric)
            except Exception as e:
                logger.error(f"Alert rules on {metric} failed: {type(e).__name__}: {e}")

    @staticmethod
    async def _evaluate_metric(metric: str) -> None:
        now = datetime.now(timezone.utc)
        async with async_session() as db:
            measurements = await measure_metric(db, metric, now)
            rules = await db.execute(select(AlertRule).where(AlertRule.metric == metric, AlertRule.enabled))
            for rule in rules.scalars().all():
                await apply_rule(db, rule, measurements, now)
            await db.commit()
