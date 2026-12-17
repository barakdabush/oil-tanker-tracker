"""Add ports.max_parallel_berths and seed 7 missing UAE oil/tanker ports with PostGIS polygons.

Revision ID: add_port_berth_cap_uae
Revises: add_vessel_state_reason
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa

from app.utils.port_zones import MAJOR_PORT_ZONE_WKT

# Frozen snapshot of the capacity table this migration originally seeded. The running app
# no longer reads hand-typed capacities (berth capacity is derived from port_daily_stats).
PORT_MAX_PARALLEL_BERTHS: dict[str, int] = {
    # Middle East / Persian Gulf / Red Sea
    "Fujairah": 16,
    "Jebel Ali": 14,
    "Hamriyah": 6,
    "Port Khalid (Sharjah)": 6,
    "Port Rashid (Dubai)": 8,
    "Ajman": 4,
    "Mina Saqr (Ras Al Khaimah)": 6,
    "Mina Zayed (Abu Dhabi)": 8,
    "Ruwais": 10,
    "Das Island": 6,
    "Khor al Fakkan": 6,
    "Shinas": 4,
    "Sohar": 6,
    "Ras Tanura": 14,
    "Jubail": 12,
    "Yanbu": 10,
    "Jeddah": 10,
    "Kharg Island": 10,
    "Bandar Abbas": 10,
    "Basrah Oil Terminal": 6,
    "Mina Al Ahmadi": 10,
    "Ras Laffan": 14,
    "Mesaieed": 8,
    "Sitra": 6,
    "Suez": 10,
    "Ain Sokhna": 6,
    # Europe
    "Rotterdam": 45,
    "Antwerp": 26,
    "Amsterdam": 18,
    "Le Havre": 10,
    "Milford Haven": 8,
    "Immingham": 10,
    "Hamburg": 14,
    "Wilhelmshaven": 6,
    "Trieste": 6,
    "Augusta": 8,
    "Genoa": 8,
    "Marseille-Fos": 12,
    "Algeciras": 12,
    "Gibraltar": 8,
    "Piraeus": 10,
    "Istanbul / Marmara": 12,
    "Mersin": 8,
    "Ceyhan": 6,
    "Novorossiysk": 8,
    "Primorsk": 6,
    "Ust-Luga": 8,
    "Gdansk": 8,
    "Gothenburg": 8,
    # Asia
    "Singapore": 42,
    "Pengerang": 10,
    "Port Klang": 12,
    "Ningbo-Zhoushan": 24,
    "Qingdao": 16,
    "Dalian": 14,
    "Tianjin": 14,
    "Shanghai": 18,
    "Hong Kong": 14,
    "Ulsan": 18,
    "Yeosu": 14,
    "Chiba": 16,
    "Yokohama": 14,
    "Jamnagar": 12,
    "Sikka": 10,
    "Mumbai": 10,
    "Vadinar": 8,
    # Americas & Africa
    "Houston": 36,
    "Corpus Christi": 16,
    "Beaumont": 14,
    "LOOP": 6,
    "New Orleans": 18,
    "Galveston": 10,
    "Cristobal": 10,
    "Balboa": 10,
    "Santos": 12,
    "Bonny": 6,
    "Lagos": 8,
    "Durban": 8,
}

DEFAULT_MAX_PARALLEL_BERTHS = 8

revision = "add_port_berth_cap_uae"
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
