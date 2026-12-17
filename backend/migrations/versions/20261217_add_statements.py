"""Add who-said-what tables (actors, statements) and news_articles.statements_extracted_at.

Revision ID: add_statements
Revises: add_data_coverage_daily
Create Date: 2026-12-17 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_statements"
down_revision: Union[str, None] = "add_data_coverage_daily"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "actors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("country", sa.String(length=64), nullable=True),
        sa.Column("role", sa.String(length=128), nullable=True),
        sa.Column("affiliation", sa.String(length=64), nullable=True),
        sa.Column("aliases", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_actors_slug", "actors", ["slug"], unique=True)

    op.create_table(
        "statements",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dedup_key", sa.String(length=64), nullable=False),
        sa.Column("speaker_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("said_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=True),
        sa.Column("is_direct_quote", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verb", sa.String(length=32), nullable=True),
        sa.Column("topic", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("stance", sa.Float(), nullable=False, server_default="0"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("extraction_method", sa.String(length=16), nullable=False, server_default="rule"),
        sa.Column("source_name", sa.String(length=128), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("article_id", sa.BigInteger(), nullable=True),
        sa.Column("mention_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.ForeignKeyConstraint(["speaker_id"], ["actors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["actors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["article_id"], ["news_articles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
    )
    op.create_index("idx_statements_speaker_time", "statements", ["speaker_id", "said_at"])
    op.create_index("idx_statements_target_time", "statements", ["target_id", "said_at"])
    op.create_index("idx_statements_said_at", "statements", ["said_at"])
    op.create_index("ix_statements_article_id", "statements", ["article_id"])

    op.add_column(
        "news_articles",
        sa.Column("statements_extracted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "idx_news_articles_statements_pending",
        "news_articles",
        ["published_at"],
        postgresql_where=sa.text("statements_extracted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_news_articles_statements_pending", table_name="news_articles")
    op.drop_column("news_articles", "statements_extracted_at")
    op.drop_index("ix_statements_article_id", table_name="statements")
    op.drop_index("idx_statements_said_at", table_name="statements")
    op.drop_index("idx_statements_target_time", table_name="statements")
    op.drop_index("idx_statements_speaker_time", table_name="statements")
    op.drop_table("statements")
    op.drop_index("ix_actors_slug", table_name="actors")
    op.drop_table("actors")
