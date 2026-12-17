"""Add actor candidates (Hebrew politicians found by title, pending approval) and actors.origin.

Revision ID: add_actor_candidates
Revises: add_statement_gdelt_files
Create Date: 2026-12-18 10:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_actor_candidates"
down_revision: Union[str, None] = "add_statement_gdelt_files"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_OBJ = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("actors", sa.Column("origin", sa.String(length=16), server_default="pack", nullable=False))
    op.create_table(
        "actor_candidates",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("domain", sa.String(length=64), nullable=False),
        sa.Column("surname", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("name_variants", postgresql.JSONB(), server_default=JSON_OBJ, nullable=False),
        sa.Column("titles", postgresql.JSONB(), server_default=JSON_OBJ, nullable=False),
        sa.Column("sightings", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.ForeignKeyConstraint(["actor_id"], ["actors.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_actor_candidates_domain_surname", "actor_candidates", ["domain", "surname"], unique=True)
    op.create_index("idx_actor_candidates_status", "actor_candidates", ["status", "sightings"])
    op.create_table(
        "actor_candidate_mentions",
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("article_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["actor_candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["article_id"], ["statement_articles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("candidate_id", "article_id"),
    )
    op.create_index("ix_actor_candidate_mentions_article_id", "actor_candidate_mentions", ["article_id"])


def downgrade() -> None:
    op.drop_index("ix_actor_candidate_mentions_article_id", table_name="actor_candidate_mentions")
    op.drop_table("actor_candidate_mentions")
    op.drop_index("idx_actor_candidates_status", table_name="actor_candidates")
    op.drop_index("uq_actor_candidates_domain_surname", table_name="actor_candidates")
    op.drop_table("actor_candidates")
    op.drop_column("actors", "origin")
