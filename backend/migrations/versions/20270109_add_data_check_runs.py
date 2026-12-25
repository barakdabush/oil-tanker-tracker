"""Keep the results of the data checks (app/services/data_checks).

Revision ID: add_data_check_runs
Revises: add_vessel_tanker_type
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_data_check_runs"
down_revision: Union[str, None] = "add_vessel_tanker_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS data_check_runs (
            check_name VARCHAR(64) NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            duration_ms INTEGER NOT NULL,
            status VARCHAR(8) NOT NULL,
            bad_rows INTEGER,
            examples JSONB NOT NULL,
            error VARCHAR(300),
            checked_until TIMESTAMPTZ,
            failed_in_a_row INTEGER NOT NULL,
            passed_in_a_row INTEGER NOT NULL,
            failing_since TIMESTAMPTZ,
            alarm BOOLEAN NOT NULL,
            PRIMARY KEY (check_name, started_at)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS data_check_runs")
