"""Add statement_gdelt_files: GDELT archive files already read by a gdelt channel.

Revision ID: add_statement_gdelt_files
Revises: add_statements
Create Date: 2026-12-18 09:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_statement_gdelt_files"
down_revision: Union[str, None] = "add_statements"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "statement_gdelt_files",
        sa.Column("channel_key", sa.String(length=64), nullable=False),
        sa.Column("stream", sa.String(length=8), nullable=False),
        sa.Column("file_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("rows_read", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_kept", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=True),
        sa.ForeignKeyConstraint(["channel_key"], ["statement_channels.key"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("channel_key", "stream", "file_ts"),
    )


def downgrade() -> None:
    op.drop_table("statement_gdelt_files")
