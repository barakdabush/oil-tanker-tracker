"""Statements: sentiment of the sentence and a narrative label.

Revision ID: add_statement_sense
Revises: add_actor_management
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_statement_sense"
down_revision: Union[str, None] = "add_actor_management"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("statements", sa.Column("sentiment", sa.Float(), nullable=True))
    op.add_column("statements", sa.Column("sentiment_label", sa.String(8), nullable=True))
    op.add_column("statements", sa.Column("sense_method", sa.String(32), nullable=True))
    op.add_column("statements", sa.Column("narrative", sa.String(24), server_default="statement", nullable=False))
    op.create_index("ix_statements_narrative", "statements", ["narrative"])
    # Existing rows: sentiment from their stance until `python -m app.statements.sense --rescore`.
    op.execute(
        "UPDATE statements SET sentiment = stance, sense_method = 'rules', sentiment_label = CASE "
        "WHEN stance <= -0.25 THEN 'negative' WHEN stance >= 0.25 THEN 'positive' ELSE 'neutral' END"
    )


def downgrade() -> None:
    op.drop_index("ix_statements_narrative", table_name="statements")
    op.drop_column("statements", "narrative")
    op.drop_column("statements", "sense_method")
    op.drop_column("statements", "sentiment_label")
    op.drop_column("statements", "sentiment")
