"""Add ports.max_parallel_berths and seed 7 missing UAE oil/tanker ports with PostGIS polygons.

Revision ID: add_port_berth_capacity_and_uae_ports
Revises: add_vessel_state_reason
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa

from app.utils.port_zones import (
    DEFAULT_MAX_PARALLEL_BERTHS,
    MAJOR_PORT_ZONE_WKT,
    PORT_MAX_PARALLEL_BERTHS,
)

revision = "add_port_berth_capacity_and_uae_ports"
down_revision = "add_vessel_state_reason"
branch_labels = None
depends_on = None

NEW_UAE_TANKER_PORTS = [
    ("Port Khalid (Sharjah)", "UAE", "Persian Gulf", "oil_terminal", 25.360, 55.376),
    ("Port Rashid (Dubai)", "UAE", "Persian Gulf", "port", 25.272, 55.278),
    ("Ajman", "UAE", "Persian Gulf", "port", 25.419, 55.439),
    ("Mina Saqr (Ras Al Khaimah)", "UAE", "Persian Gulf", "oil_terminal", 25.975, 56.048),
    ("Mina Zayed (Abu Dhabi)", "UAE", "Persian Gulf", "oil_terminal", 24.525, 54.380),
    ("Ruwais", "UAE", "Persian Gulf", "refinery", 24.133, 52.733),
    ("Das Island", "UAE", "Persian Gulf", "oil_terminal", 25.150, 52.875),
]


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE ports ADD COLUMN IF NOT EXISTS max_parallel_berths INTEGER"))

    conn = op.get_bind()

    for name, country, region, port_type, lat, lon in NEW_UAE_TANKER_PORTS:
        exists = conn.execute(
            sa.text("SELECT id FROM ports WHERE LOWER(name) = LOWER(:name) LIMIT 1"),
            {"name": name},
        ).scalar()
        if not exists:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO ports (name, country, region, port_type, latitude, longitude, position, max_parallel_berths)
                    VALUES (
                        :name,
                        :country,
                        :region,
                        :port_type,
                        :lat,
                        :lon,
                        ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography,
                        :cap
                    )
                    """
                ),
                {
                    "name": name,
                    "country": country,
                    "region": region,
                    "port_type": port_type,
                    "lat": lat,
                    "lon": lon,
                    "cap": PORT_MAX_PARALLEL_BERTHS.get(name, DEFAULT_MAX_PARALLEL_BERTHS),
                },
            )

    # Apply berth & anchorage PostGIS polygons for the newly added UAE ports
    for name, _, _, _, _, _ in NEW_UAE_TANKER_PORTS:
        zones = MAJOR_PORT_ZONE_WKT.get(name)
        if not zones:
            continue
        conn.execute(
            sa.text(
                """
                UPDATE ports
                SET berth_boundary = ST_GeomFromText(:berth_wkt, 4326),
                    anchorage_boundary = ST_GeomFromText(:anch_wkt, 4326)
                WHERE LOWER(name) = LOWER(:name)
                """
            ),
            {
                "name": name,
                "berth_wkt": zones["berth"],
                "anch_wkt": zones["anchorage"],
            },
        )

    # Seed max_parallel_berths for all known ports where it is currently NULL
    for port_name, cap in PORT_MAX_PARALLEL_BERTHS.items():
        conn.execute(
            sa.text(
                """
                UPDATE ports
                SET max_parallel_berths = :cap
                WHERE LOWER(name) = LOWER(:name)
                  AND max_parallel_berths IS NULL
                """
            ),
            {"name": port_name, "cap": cap},
        )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE ports DROP COLUMN IF EXISTS max_parallel_berths"))
