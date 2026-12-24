"""Add alert_rules and triggered_alerts, with four starter rules.

Revision ID: add_alert_rules
Revises: add_sts_assessment
Create Date: 2027-01-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_alert_rules"
down_revision: Union[str, None] = "add_sts_assessment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STARTER_RULES = [
    {"metric": "port_wait_hours", "direction": "any", "threshold": 6.0, "unit": "absolute"},
    {"metric": "port_waiting_ships", "direction": "up", "threshold": 10.0, "unit": "absolute"},
    {"metric": "chokepoint_transits", "direction": "any", "threshold": 30.0, "unit": "percent"},
    {"metric": "brent_price", "direction": "any", "threshold": 3.0, "unit": "percent"},
]


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("alert_rules"):
        return
    alert_rules = op.create_table(
        "alert_rules",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_table(
        "triggered_alerts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("rule_id", sa.Integer(), sa.ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("target_name", sa.String(255), nullable=False),
        sa.Column("current_value", sa.Float(), nullable=False),
        sa.Column("baseline_value", sa.Float(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_triggered_alerts_open",
        "triggered_alerts",
        ["rule_id", "target_id"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_index("idx_triggered_alerts_resolved_at", "triggered_alerts", ["resolved_at"])
    op.bulk_insert(alert_rules, STARTER_RULES)


def downgrade() -> None:
    op.drop_table("triggered_alerts")
    op.drop_table("alert_rules")
