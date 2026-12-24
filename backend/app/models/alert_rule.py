"""User-defined alert rules and the alerts they raise."""

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, text

from app.database import Base


class AlertRule(Base):
    """Raise an alert when a metric moves away from its normal level by more than `threshold`."""

    __tablename__ = "alert_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    metric = Column(String(32), nullable=False)  # a key of app.utils.alert_rules.METRIC_SPECS
    target_id = Column(Integer, nullable=True)  # port or chokepoint id; NULL watches all of them
    direction = Column(String(8), nullable=False)  # up | down | any
    threshold = Column(Float, nullable=False)
    unit = Column(String(16), nullable=False)  # absolute (hours, ships, USD) | percent
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)


class TriggeredAlert(Base):
    """One period during which a rule's condition held for one target."""

    __tablename__ = "triggered_alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(Integer, ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False)
    target_id = Column(Integer, nullable=False)  # 0 when the metric has no target (oil price)
    target_name = Column(String(255), nullable=False)
    current_value = Column(Float, nullable=False)
    baseline_value = Column(Float, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)
    last_measured_at = Column(DateTime(timezone=True), nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # At most one open alert per rule and target, whichever process evaluates the rule
        Index(
            "uq_triggered_alerts_open",
            "rule_id",
            "target_id",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
        Index("idx_triggered_alerts_resolved_at", "resolved_at"),
    )
