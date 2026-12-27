"""Store per finished day how many tankers sailed and how fast, without river barges.

The worker fills the table, also for the past (app/services/fleet_movement.py). It replaces
oil_market_snapshots.avg_fleet_speed, which counted ships at rest and river barges. That column is emptied; its old
values stay in data_repair_undo, and the downgrade puts them back. The column itself stays for now, as the version
that still runs during the deploy reads it.

Revision ID: add_fleet_movement_daily
Revises: add_vessel_is_other_ship
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "add_fleet_movement_daily"
down_revision: Union[str, None] = "add_vessel_is_other_ship"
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
    op.execute("""
        INSERT INTO data_repair_undo (table_name, row_key, old_values)
        SELECT 'oil_market_snapshots', snapshot_date::text, jsonb_build_object('avg_fleet_speed', avg_fleet_speed)
        FROM oil_market_snapshots WHERE avg_fleet_speed IS NOT NULL
        ON CONFLICT (table_name, row_key) DO UPDATE SET old_values = EXCLUDED.old_values
    """)
    op.execute("UPDATE oil_market_snapshots SET avg_fleet_speed = NULL WHERE avg_fleet_speed IS NOT NULL")


def downgrade() -> None:
    op.execute("""
        UPDATE oil_market_snapshots s SET avg_fleet_speed = (u.old_values ->> 'avg_fleet_speed')::float
        FROM data_repair_undo u WHERE u.table_name = 'oil_market_snapshots' AND u.row_key = s.snapshot_date::text
    """)
    op.execute("DELETE FROM data_repair_undo WHERE table_name = 'oil_market_snapshots'")
    op.execute("DROP TABLE IF EXISTS fleet_movement_daily")
