"""Remember which parts of a one-time data repair are finished (app/services/draft_repair.py).

Revision ID: add_data_repairs
Revises: add_data_check_runs
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_data_repairs"
down_revision: Union[str, None] = "add_data_check_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS data_repairs (
            name VARCHAR(32) NOT NULL,
            part VARCHAR(40) NOT NULL,
            rows_changed INTEGER NOT NULL,
            done_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (name, part)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS data_repairs")
