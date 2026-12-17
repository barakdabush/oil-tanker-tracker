"""Actors managed in the database: active flag and updated_at.

Revision ID: add_actor_management
Revises: add_actor_candidates
Create Date: 2026-12-18 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_actor_management"
down_revision: Union[str, None] = "add_actor_candidates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("actors", sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False))
    op.add_column("actors", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("actors", "updated_at")
    op.drop_column("actors", "active")
