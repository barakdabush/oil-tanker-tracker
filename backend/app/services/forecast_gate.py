"""Validation gate: only show a forecast model if its backtest clears explicit limits.

The gate reads the JSON written by ``scripts.pillar_backtest --out`` and evaluates one
(symbol, feature) row at the configured horizon. Statuses:

* ``passed``      - all limits cleared, model is shown.
* ``failed``      - backtest exists but misses a limit, model is withheld.
* ``unvalidated`` - no usable (missing/stale/too-few-samples) evidence; hidden by default
                    (``FORECAST_GATE_HIDE_UNVALIDATED``) until a passing report exists.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import settings
from app.schemas.forecast import (
    BottomLineForecastResponse,
    DeepModelForecast,
    ForecastDriver,
    ForecastPillar,
    ModelGate,
)

logger = logging.getLogger(__name__)

# Feature keys produced by the backtest -> gate keys exposed in the API.
GATED_FEATURES = {"combined": "four_pillar", "deep_ensemble": "deep_ensemble"}

# What a withheld headline forecast says instead of an outlook
WITHHELD_OUTLOOK = {
    "headline_summary": "Price forecast withheld until the model clears validation.",
    "verdict": "Withheld",
    "direction": "neutral",
}


@dataclass(frozen=True)
class GateThresholds:
    horizon: str
    min_samples: int
    min_skill_pct: float
    max_dm_p: float
    min_coverage_pct: float
    max_coverage_pct: float
    max_report_age_days: int
    hide_unvalidated: bool

    @classmethod
    def from_settings(cls) -> "GateThresholds":
        return cls(
            horizon=settings.FORECAST_GATE_HORIZON,
            min_samples=settings.FORECAST_GATE_MIN_SAMPLES,
            min_skill_pct=settings.FORECAST_GATE_MIN_SKILL_PCT,
            max_dm_p=settings.FORECAST_GATE_MAX_DM_P,
            min_coverage_pct=settings.FORECAST_GATE_MIN_COVERAGE_PCT,
            max_coverage_pct=settings.FORECAST_GATE_MAX_COVERAGE_PCT,
            max_report_age_days=settings.FORECAST_GATE_MAX_REPORT_AGE_DAYS,
            hide_unvalidated=settings.FORECAST_GATE_HIDE_UNVALIDATED,
        )


def _report_is_stale(generated_at: Optional[str], max_age_days: int, now: datetime) -> bool:
    if not generated_at:
        return True
    try:
        ts = datetime.fromisoformat(generated_at)
    except ValueError:
        return True
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (now - ts).days > max_age_days


def evaluate_gate(
    report: Optional[dict[str, Any]],
    symbol: str,
    feature: str,
    thresholds: GateThresholds,
    now: Optional[datetime] = None,
) -> ModelGate:
    """Evaluate one model against the limits. ``report`` is the parsed backtest JSON (or None)."""
    now = now or datetime.now(timezone.utc)
    limits = {
        "horizon": thresholds.horizon,
        "min_samples": thresholds.min_samples,
        "min_skill_pct": thresholds.min_skill_pct,
        "max_dm_p": thresholds.max_dm_p,
        "coverage_range_pct": [thresholds.min_coverage_pct, thresholds.max_coverage_pct],
    }

    def unvalidated(reason: str) -> ModelGate:
        return ModelGate(
            status="unvalidated", show=not thresholds.hide_unvalidated, reasons=[reason], limits=limits
        )

    if not report:
        return unvalidated("No backtest report found")
    if _report_is_stale(report.get("generated_at"), thresholds.max_report_age_days, now):
        return unvalidated(f"Backtest report older than {thresholds.max_report_age_days} days")

    row = next(
        (
            r for r in report.get("rows", [])
            if r.get("symbol") == symbol and r.get("feature") == feature and r.get("horizon") == thresholds.horizon
        ),
        None,
    )
    if row is None:
        return unvalidated(f"No {thresholds.horizon} backtest row for {symbol}")
    if (row.get("n") or 0) < thresholds.min_samples:
        return unvalidated(f"Only {row.get('n') or 0} backtest samples (need {thresholds.min_samples})")

    reasons: list[str] = []
    skill, dm_p, cov = row.get("mae_skill_vs_rw_pct"), row.get("dm_p_value"), row.get("band_coverage_pct")
    if skill is None or skill <= thresholds.min_skill_pct:
        reasons.append(f"Skill vs random walk {skill if skill is not None else 'n/a'}% (need > {thresholds.min_skill_pct}%)")
    if dm_p is None or dm_p >= thresholds.max_dm_p:
        reasons.append(f"Diebold-Mariano p={dm_p if dm_p is not None else 'n/a'} (need < {thresholds.max_dm_p})")
    if cov is not None and not (thresholds.min_coverage_pct <= cov <= thresholds.max_coverage_pct):
        reasons.append(
            f"Band coverage {cov}% outside {thresholds.min_coverage_pct}-{thresholds.max_coverage_pct}%"
        )

    metrics = {
        k: row.get(k)
        for k in ("n", "mae_skill_vs_rw_pct", "dm_p_value", "hit_rate_pct", "spearman_ic", "band_coverage_pct")
    }
    return ModelGate(
        status="failed" if reasons else "passed",
        show=not reasons,
        reasons=reasons,
        metrics=metrics,
        limits=limits,
        validated_at=report.get("generated_at"),
    )


_report_cache: dict[str, tuple[float, Optional[dict[str, Any]]]] = {}


def load_gate_report(path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Load the backtest JSON, re-reading only when the file's mtime changes."""
    report_path = Path(path or settings.FORECAST_GATE_REPORT_PATH)
    if not report_path.is_absolute():
        report_path = Path(__file__).resolve().parents[2] / report_path
    try:
        mtime = report_path.stat().st_mtime
    except OSError:
        return None
    cached = _report_cache.get(str(report_path))
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        parsed = json.loads(report_path.read_text())
    except (OSError, ValueError) as exc:
        logger.warning("Unreadable forecast gate report %s: %s", report_path, exc)
        parsed = None
    _report_cache[str(report_path)] = (mtime, parsed)
    return parsed


def gate_all(symbol: str, report: Optional[dict[str, Any]] = None, thresholds: Optional[GateThresholds] = None) -> dict[str, ModelGate]:
    report = report if report is not None else load_gate_report()
    thresholds = thresholds or GateThresholds.from_settings()
    return {
        gate_key: evaluate_gate(report, symbol, feature, thresholds)
        for feature, gate_key in GATED_FEATURES.items()
    }


def withhold_notice(gate: ModelGate, label: str) -> str:
    return f"{label} forecast withheld: it has not cleared our validation limits. " + "; ".join(gate.reasons)


def _observed_part_of_pillar(pillar: ForecastPillar, news_counts: str) -> ForecastPillar:
    """The news pillar is itself a predicted price move, so only its counts stay."""
    if pillar.key != "news_analogs":
        return pillar
    return pillar.model_copy(
        update={"score": None, "direction": "withheld", "summary": news_counts, "metrics": [news_counts]}
    )


def _observed_part_of_driver(driver: ForecastDriver) -> ForecastDriver:
    """A driver without its expected move. The direction and text of a news driver are predicted too."""
    updates: dict[str, Any] = {"expected_move_pct": None, "horizon": None, "confidence_pct": None}
    if driver.source_type == "news":
        updates.update(impact_direction="withheld", detail="Recent headline. Its expected effect on the price is withheld.")
    return driver.model_copy(update=updates)


def apply_forecast_gate(
    resp: BottomLineForecastResponse,
    deep_model: Optional[DeepModelForecast],
    gates: Optional[dict[str, ModelGate]] = None,
) -> BottomLineForecastResponse:
    """Return a copy of ``resp`` with failing models removed. Never mutates the cached ``resp``.

    A withheld 4-pillar forecast keeps what was measured (headlines, counts, past price moves) and
    drops every predicted price, return, band and chance, also in the pillars and drivers. The
    composite score goes too, because the predicted effect of the news is part of it. The swing and
    spike signals are inside the horizons, so they are withheld with them: the site hides them too.
    A withheld deep model is dropped entirely.
    """
    if not settings.FORECAST_GATE_ENABLED:
        return resp.model_copy(update={"deep_model": deep_model})
    gates = gates if gates is not None else gate_all(resp.symbol)
    updates: dict[str, Any] = {"model_gates": gates, "deep_model": deep_model}
    if not gates["deep_ensemble"].show:
        updates["deep_model"] = None
    if not gates["four_pillar"].show:
        news_counts = (
            f"{resp.active_news_count_48h} news events in the last 48 hours, "
            f"{resp.analog_memory_size} events in the history"
        )
        updates.update(
            WITHHELD_OUTLOOK,
            horizons={},
            forecast_withheld=True,
            withheld_reason=withhold_notice(gates["four_pillar"], "Headline"),
            composite_score=None,
            pillars=[_observed_part_of_pillar(p, news_counts) for p in resp.pillars],
            top_drivers=[_observed_part_of_driver(d) for d in resp.top_drivers],
        )
    return resp.model_copy(update=updates)
