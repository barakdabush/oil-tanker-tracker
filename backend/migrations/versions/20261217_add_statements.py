"""Add who-said-what tables: actors, statement_channels, statement_articles, statements.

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

JSON_LIST = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "actors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("country", sa.String(length=64), nullable=True),
        sa.Column("role", sa.String(length=128), nullable=True),
        sa.Column("affiliations", postgresql.JSONB(), server_default=JSON_LIST, nullable=False),
        sa.Column("aliases", postgresql.JSONB(), server_default=JSON_LIST, nullable=False),
        sa.Column("domains", postgresql.JSONB(), server_default=JSON_LIST, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_actors_slug", "actors", ["slug"], unique=True)

    op.create_table(
        "statement_channels",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("domains", postgresql.JSONB(), server_default=JSON_LIST, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("settings", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("in_config", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=16), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_item_count", sa.Integer(), nullable=True),
        sa.Column("items_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "statement_articles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("channel_key", sa.String(length=64), nullable=False),
        sa.Column("url_hash", sa.String(length=64), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("source_name", sa.String(length=160), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("news_article_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["channel_key"], ["statement_channels.key"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["news_article_id"], ["news_articles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_statement_articles_channel_url", "statement_articles", ["channel_key", "url_hash"], unique=True)
    op.create_index(
        "idx_statement_articles_pending", "statement_articles", ["published_at"],
        postgresql_where=sa.text("extracted_at IS NULL"),
    )
    op.create_index("idx_statement_articles_news_article", "statement_articles", ["channel_key", "news_article_id"])

    op.create_table(
        "statements",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dedup_key", sa.String(length=64), nullable=False),
        sa.Column("speaker_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("said_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("is_direct_quote", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verb", sa.String(length=32), nullable=True),
        sa.Column("topic", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("stance", sa.Float(), nullable=False, server_default="0"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("extraction_method", sa.String(length=16), nullable=False, server_default="rule"),
        sa.Column("domains", postgresql.JSONB(), server_default=JSON_LIST, nullable=False),
        sa.Column("channel_key", sa.String(length=64), nullable=True),
        sa.Column("source_name", sa.String(length=160), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("article_id", sa.BigInteger(), nullable=True),
        sa.Column("mention_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.ForeignKeyConstraint(["speaker_id"], ["actors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["actors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["channel_key"], ["statement_channels.key"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["article_id"], ["statement_articles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
    )
    op.create_index("idx_statements_speaker_time", "statements", ["speaker_id", "said_at"])
    op.create_index("idx_statements_target_time", "statements", ["target_id", "said_at"])
    op.create_index("idx_statements_said_at", "statements", ["said_at"])
    op.create_index("ix_statements_article_id", "statements", ["article_id"])
    op.create_index("idx_statements_domains", "statements", ["domains"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_table("statements")
    op.drop_table("statement_articles")
    op.drop_table("statement_channels")
    op.drop_index("ix_actors_slug", table_name="actors")
    op.drop_table("actors")
