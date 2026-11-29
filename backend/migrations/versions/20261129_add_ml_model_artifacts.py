"""Add ml_model_artifacts table for continuous training weights and OOS metrics.

Revision ID: add_ml_model_artifacts
Revises: add_eta_updated_at
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "add_ml_model_artifacts"
down_revision = "add_eta_updated_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ml_model_artifacts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("model_type", sa.String(length=32), nullable=False),
        sa.Column("horizon", sa.String(length=8), nullable=False),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_cutoff_date", sa.Date(), nullable=True),
        sa.Column("train_samples", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
        sa.Column("model_blob", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol", "model_type", "horizon", name="uq_ml_model_artifact_key"),
    )
    op.create_index("ix_ml_model_artifacts_symbol", "ml_model_artifacts", ["symbol"])


def downgrade() -> None:
    op.drop_index("ix_ml_model_artifacts_symbol", table_name="ml_model_artifacts")
    op.drop_table("ml_model_artifacts")
