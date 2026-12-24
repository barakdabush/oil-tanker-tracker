"""Types shared by the alert rule logic and the evaluator."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricSpec:
    """What a rule on this metric may watch and when a percent change means something."""

    target_kind: str  # port | chokepoint | none
    # Percent changes from a smaller normal level are noise (0.2 h -> 0.6 h is +200%)
    min_percent_baseline: float


@dataclass(frozen=True)
class Measurement:
    """A metric's current value for one target next to its normal level."""

    target_id: int
    target_name: str
    current: float
    baseline: float
