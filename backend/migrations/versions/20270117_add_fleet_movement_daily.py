"""Store per finished day how many tankers sailed and how fast, without river barges.

A new table next to oil_market_snapshots, which keeps its old columns until the price model is trained again. The
worker fills it, also for the past (app/services/fleet_movement.py).

Revision ID: add_fleet_movement_daily
Revises: remove_weekend_prices
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_fleet_movement_daily"
down_revision: Union[str, None] = "remove_weekend_prices"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS fleet_movement_daily (
            day DATE PRIMARY KEY,
            ships_heard INTEGER,
            ships_moving INTEGER,
            moving_share_pct DOUBLE PRECISION,
            moving_speed_kn DOUBLE PRECISION,
            loaded_ships_moving INTEGER,
            loaded_speed_kn DOUBLE PRECISION,
            empty_ships_moving INTEGER,
            empty_speed_kn DOUBLE PRECISION,
            same_ships_heard INTEGER,
            same_ships_share_change_pts DOUBLE PRECISION,
            same_ships_moving INTEGER,
            same_ships_speed_change_kn DOUBLE PRECISION,
            new_ais_gaps INTEGER,
            ended_ais_gaps INTEGER,
            ended_gap_hours_avg DOUBLE PRECISION,
            waiting_ships INTEGER,
            floating_storage_ships INTEGER,
            port_wait_hours DOUBLE PRECISION,
            shown_ships_rule INTEGER NOT NULL,
            calculation INTEGER NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fleet_movement_daily")
