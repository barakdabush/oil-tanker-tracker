"""Add 11 high-traffic oil/tanker ports with PostGIS berth & anchorage polygons.

Data-driven expansion based on live unmatched commercial tanker clusters:
  - Gulf of Oman / UAE: Khor al Fakkan, Shinas, Hamriyah (plus widened Fujairah anchorage)
  - NW Europe: Amsterdam, Le Havre
  - SE / East Asia: Pengerang (Malaysia / Singapore EOPL), Hong Kong
  - East Med: Istanbul / Marmara, Mersin
  - Americas (Panama Canal): Cristobal (Atlantic), Balboa (Pacific)

Idempotent: uses `ON CONFLICT (name) DO NOTHING` for inserts and updates
`berth_boundary`/`anchorage_boundary` from `MAJOR_PORT_ZONE_WKT`.

Revision ID: add_missing_major_tanker_ports
Revises: recalculate_port_daily_stats
Create Date: 2026-12-03
"""

from typing import Sequence, Union
from alembic import op
from sqlalchemy import text

from app.utils.port_zones import MAJOR_PORT_ZONE_WKT


revision: str = "add_missing_major_tanker_ports"
down_revision: Union[str, None] = "recalculate_port_daily_stats"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_MAJOR_TANKER_PORTS = [
    ("Khor al Fakkan", "UAE", "Gulf of Oman", "oil_terminal", 25.355, 56.365),
    ("Shinas", "Oman", "Gulf of Oman", "oil_terminal", 24.743, 56.467),
    ("Hamriyah", "UAE", "Persian Gulf", "oil_terminal", 25.465, 55.495),
    ("Amsterdam", "Netherlands", "North Sea", "oil_terminal", 52.405, 4.815),
    ("Pengerang", "Malaysia", "Southeast Asia", "oil_terminal", 1.350, 104.117),
    ("Istanbul / Marmara", "Turkey", "Mediterranean", "port", 40.960, 28.920),
    ("Mersin", "Turkey", "Mediterranean", "oil_terminal", 36.795, 34.640),
    ("Cristobal", "Panama", "Caribbean", "port", 9.350, -79.900),
    ("Balboa", "Panama", "Central America", "port", 8.950, -79.567),
    ("Hong Kong", "Hong Kong", "East Asia", "port", 22.330, 114.115),
    ("Le Havre", "France", "English Channel", "oil_terminal", 49.480, 0.120),
]

UPDATED_ZONE_PORTS = [p[0] for p in NEW_MAJOR_TANKER_PORTS] + ["Fujairah"]


def upgrade() -> None:
    conn = op.get_bind()

    for name, country, region, port_type, lat, lon in NEW_MAJOR_TANKER_PORTS:
        conn.execute(
            text("""
                INSERT INTO ports (name, country, region, port_type, latitude, longitude, position)
                VALUES (
                    :name,
                    :country,
                    :region,
                    :port_type,
                    :lat,
                    :lon,
                    ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography
                )
                ON CONFLICT (name) DO NOTHING
            """),
            {
                "name": name,
                "country": country,
                "region": region,
                "port_type": port_type,
                "lat": lat,
                "lon": lon,
            },
        )

    for port_name in UPDATED_ZONE_PORTS:
        zones = MAJOR_PORT_ZONE_WKT.get(port_name)
        if not zones:
            continue
        conn.execute(
            text("""
                UPDATE ports
                SET
                    berth_boundary = ST_GeomFromText(:berth_wkt, 4326),
                    anchorage_boundary = ST_GeomFromText(:anch_wkt, 4326)
                WHERE name = :name
            """),
            {
                "name": port_name,
                "berth_wkt": zones["berth"],
                "anch_wkt": zones["anchorage"],
            },
        )


def downgrade() -> None:
    conn = op.get_bind()
    names = [p[0] for p in NEW_MAJOR_TANKER_PORTS]
    conn.execute(
        text("DELETE FROM ports WHERE name = ANY(:names)"),
        {"names": names},
    )
    # Restore previous Fujairah anchorage east bound (56.65)
    conn.execute(
        text("""
            UPDATE ports
            SET anchorage_boundary = ST_GeomFromText(
                'MULTIPOLYGON(((56.35 24.98, 56.65 24.98, 56.65 25.32, 56.35 25.32, 56.35 24.98)))',
                4326
            )
            WHERE name = 'Fujairah'
        """)
    )
