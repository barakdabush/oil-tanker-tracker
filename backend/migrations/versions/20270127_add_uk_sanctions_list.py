"""Hold the UK Sanctions List beside the US one. Filled by the worker when it starts.

Revision ID: add_uk_sanctions_list
Revises: add_sts_open_meetings
"""

from alembic import op

revision = "add_uk_sanctions_list"
down_revision = "add_sts_open_meetings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS uk_sanctioned_vessels (
            uid VARCHAR(32) PRIMARY KEY,
            imo BIGINT,
            name VARCHAR(255) NOT NULL,
            regime VARCHAR(255) NOT NULL,
            measures VARCHAR(255),
            designated_on DATE
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_uk_sanctioned_vessels_imo ON uk_sanctioned_vessels (imo)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sanctions_list_copies (
            listed_by VARCHAR(8) PRIMARY KEY,
            list_date DATE NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL,
            etag VARCHAR(128),
            ships INTEGER NOT NULL
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sanctions_list_copies")
    op.execute("DROP TABLE IF EXISTS uk_sanctioned_vessels")
