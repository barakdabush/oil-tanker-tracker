"""Count the new satellite images per day, so that a restart does not start the limit again.

Revision ID: add_satellite_image_days
Revises: add_uk_sanctions_list
"""

from alembic import op

revision = "add_satellite_image_days"
down_revision = "add_uk_sanctions_list"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS satellite_image_days (
            day DATE PRIMARY KEY,
            new_images INTEGER NOT NULL
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS satellite_image_days")
