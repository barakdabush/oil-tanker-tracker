"""Add PostGIS berth_boundary and anchorage_boundary MultiPolygons to ports.

Replaces naive 5 km / 25 km point-distance circles with verified terminal berth
and offshore tanker anchorage polygons for the top global oil ports, preventing
inland river barges (e.g. Dordrecht/Papendrecht near Rotterdam) and non-commercial
coastal barge anchorages (e.g. Batam south of Singapore) from inflating port queues.

Revision ID: add_port_zone_polygons
Revises: add_deep_forecast_snapshots
Create Date: 2026-12-03
"""

from typing import Sequence, Union
from alembic import op

from app.utils.port_zones import MAJOR_PORT_ZONE_WKT


revision: str = "add_port_zone_polygons"
down_revision: Union[str, None] = "add_deep_forecast_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ports "
        "ADD COLUMN IF NOT EXISTS berth_boundary geometry(MultiPolygon, 4326)"
    )
    op.execute(
        "ALTER TABLE ports "
        "ADD COLUMN IF NOT EXISTS anchorage_boundary geometry(MultiPolygon, 4326)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_ports_berth_boundary "
        "ON ports USING GIST (berth_boundary)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_ports_anchorage_boundary "
        "ON ports USING GIST (anchorage_boundary)"
    )

    for name, zones in MAJOR_PORT_ZONE_WKT.items():
        safe_name = name.replace("'", "''")
        berth_wkt = zones["berth"]
        anchorage_wkt = zones["anchorage"]
        op.execute(
            f"UPDATE ports "
            f"SET berth_boundary = ST_GeomFromText('{berth_wkt}', 4326), "
            f"    anchorage_boundary = ST_GeomFromText('{anchorage_wkt}', 4326) "
            f"WHERE name = '{safe_name}' "
            f"  AND (berth_boundary IS NULL OR anchorage_boundary IS NULL)"
        )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_ports_anchorage_boundary")
    op.execute("DROP INDEX IF EXISTS idx_ports_berth_boundary")
    op.execute("ALTER TABLE ports DROP COLUMN IF EXISTS anchorage_boundary")
    op.execute("ALTER TABLE ports DROP COLUMN IF EXISTS berth_boundary")
