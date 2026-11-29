"""Add unlocode_ports, vessel_schedules, and vessel_schedule_history tables and fix rollover ETAs.

Revision ID: add_vessel_schedules
Revises: add_ovx_close
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "add_vessel_schedules"
down_revision = "add_ovx_close"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS unlocode_ports (
            locode VARCHAR(16) PRIMARY KEY,
            name VARCHAR(255) NOT NULL,
            normalized_name VARCHAR(255) NOT NULL,
            country_code VARCHAR(2) NOT NULL,
            region VARCHAR(64) NOT NULL,
            latitude DOUBLE PRECISION NOT NULL,
            longitude DOUBLE PRECISION NOT NULL,
            is_anchorage BOOLEAN NOT NULL DEFAULT FALSE,
            oil_port_id INTEGER REFERENCES ports(id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_unlocode_ports_name ON unlocode_ports (name)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_unlocode_ports_normalized_name ON unlocode_ports (normalized_name)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_unlocode_ports_country_code ON unlocode_ports (country_code)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_unlocode_ports_region ON unlocode_ports (region)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_unlocode_ports_oil_port_id ON unlocode_ports (oil_port_id)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS vessel_schedules (
            mmsi BIGINT PRIMARY KEY REFERENCES vessels(mmsi) ON DELETE CASCADE,
            raw_destination VARCHAR(255),
            resolved_locode VARCHAR(16) REFERENCES unlocode_ports(locode) ON DELETE SET NULL,
            match_method VARCHAR(32),
            match_confidence DOUBLE PRECISION,
            reported_eta TIMESTAMPTZ,
            original_eta TIMESTAMPTZ,
            calculated_eta TIMESTAMPTZ,
            remaining_distance_nm DOUBLE PRECISION,
            assumed_speed_knots DOUBLE PRECISION,
            delay_hours DOUBLE PRECISION,
            eta_slippage_hours DOUBLE PRECISION,
            schedule_status VARCHAR(24) NOT NULL DEFAULT 'unmapped',
            route_type VARCHAR(16),
            route_geojson JSONB,
            last_routed_lat DOUBLE PRECISION,
            last_routed_lon DOUBLE PRECISION,
            voyage_started_at TIMESTAMPTZ,
            evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_vessel_schedules_resolved_locode ON vessel_schedules (resolved_locode)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_vessel_schedules_schedule_status ON vessel_schedules (schedule_status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_vessel_schedules_evaluated_at ON vessel_schedules (evaluated_at)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_vessel_schedules_status_eval ON vessel_schedules (schedule_status, evaluated_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_vessel_schedules_locode_status ON vessel_schedules (resolved_locode, schedule_status)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS vessel_schedule_history (
            id UUID PRIMARY KEY,
            mmsi BIGINT NOT NULL REFERENCES vessels(mmsi) ON DELETE CASCADE,
            resolved_locode VARCHAR(16) REFERENCES unlocode_ports(locode) ON DELETE SET NULL,
            raw_destination VARCHAR(255),
            voyage_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            original_eta TIMESTAMPTZ,
            final_reported_eta TIMESTAMPTZ,
            actual_arrival_at TIMESTAMPTZ,
            actual_berth_at TIMESTAMPTZ,
            transit_delay_hours DOUBLE PRECISION,
            anchorage_wait_hours DOUBLE PRECISION,
            eta_updates_count INTEGER NOT NULL DEFAULT 0,
            max_slippage_hours DOUBLE PRECISION,
            outcome VARCHAR(24) NOT NULL DEFAULT 'in_progress'
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_vshist_mmsi ON vessel_schedule_history (mmsi)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_vshist_resolved_locode ON vessel_schedule_history (resolved_locode)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_vshist_outcome ON vessel_schedule_history (outcome)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_vshist_mmsi_started ON vessel_schedule_history (mmsi, voyage_started_at)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_vshist_locode_outcome ON vessel_schedule_history (resolved_locode, outcome)"
    )

    # One-time cleanup: shift ETAs that jumped +1 year due to the old month < now.month bug
    op.execute(
        """
        UPDATE vessels
        SET eta = eta - INTERVAL '1 year'
        WHERE eta > NOW() + INTERVAL '180 days'
        """
    )


def downgrade() -> None:
    op.drop_table("vessel_schedule_history")
    op.drop_table("vessel_schedules")
    op.drop_table("unlocode_ports")
