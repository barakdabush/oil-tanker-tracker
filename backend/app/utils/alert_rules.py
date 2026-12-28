"""Decide whether a measured change satisfies an alert rule."""

from typing import Optional

from app.types.alert_rules import Measurement, MetricSpec

METRIC_SPECS: dict[str, MetricSpec] = {
    # Typical finished wait of the last 7 days against that of the 30 days before
    "port_wait_hours": MetricSpec(target_kind="port", min_percent_baseline=2.0),
    # Ships waiting now against the median of the last 7 days
    "port_waiting_ships": MetricSpec(target_kind="port", min_percent_baseline=5.0),
    # Tankers entering in the last 24 h against the daily average of the 7 days before
    "chokepoint_transits": MetricSpec(target_kind="chokepoint", min_percent_baseline=10.0),
    # Latest Brent price against 24 h earlier
    "brent_price": MetricSpec(target_kind="none", min_percent_baseline=0.01),
}

# An open alert ends once the change falls below this share of the threshold, so a value
# hovering at the threshold does not open and close alerts repeatedly.
RELEASE_SHARE = 0.8


def measured_change(measurement: Measurement, metric: str, unit: str) -> Optional[float]:
    """Signed change from normal in the rule's unit, or None when it cannot be judged."""
    difference = measurement.current - measurement.baseline
    if unit == "absolute":
        return difference
    if measurement.baseline < METRIC_SPECS[metric].min_percent_baseline:
        return None
    return difference / measurement.baseline * 100.0


def change_exceeds(change: float, direction: str, threshold: float, already_open: bool = False) -> bool:
    """Whether `change` raises an alert, or keeps an open one alive."""
    limit = threshold * RELEASE_SHARE if already_open else threshold
    size = {"up": change, "down": -change, "any": abs(change)}[direction]
    return size >= limit
