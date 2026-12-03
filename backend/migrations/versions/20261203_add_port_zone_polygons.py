"""Deduplicate ports, clear corrupted drafts, and add PostGIS berth/anchorage polygons.

Runs automatically via the `migrate` service (`alembic upgrade head`) on deploy:
1. Deduplicates `ports` (remapping all foreign keys to canonical MIN(id) per name)
   and enforces `UNIQUE (name)` so re-seeding can never create duplicates again.
2. Clears corrupted AIS draft values (< 1.0 m or > 25.5 m) left by the historical
   draft/10 bug without fabricating data, letting live AIS repopulate clean meters.
3. Normalizes `port_daily_stats.avg_wait_hours = NULL` where `anchored_waiting_count = 0`.
4. Adds PostGIS `berth_boundary` and `anchorage_boundary` MultiPolygon columns + GIST
   indexes and seeds verified zones for the top 11 global oil terminals.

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
    # ------------------------------------------------------------------
    # 1. Deduplicate `ports` (keep lowest id per port name) + unique index
    # ------------------------------------------------------------------
    op.execute("""
        CREATE TEMP TABLE _port_dedup_map ON COMMIT DROP AS
        SELECT
            p.id AS old_id,
            canon.keep_id AS new_id
        FROM ports p
        JOIN (
            SELECT name, MIN(id) AS keep_id
            FROM ports
            GROUP BY name
        ) canon ON canon.name = p.name
        WHERE p.id <> canon.keep_id
    """)

    op.execute("""
        UPDATE vessels v
        SET current_port_id = m.new_id
        FROM _port_dedup_map m
        WHERE v.current_port_id = m.old_id
    """)

    op.execute("""
        UPDATE vessel_state_history h
        SET port_id = m.new_id
        FROM _port_dedup_map m
        WHERE h.port_id = m.old_id
    """)

    op.execute("""
        UPDATE cargo_events c
        SET port_id = m.new_id
        FROM _port_dedup_map m
        WHERE c.port_id = m.old_id
    """)

    op.execute("""
        INSERT INTO port_daily_stats (
            port_id, stat_date, berthed_count, anchored_waiting_count,
            avg_wait_hours, utilization_pct, updated_at
        )
        SELECT
            m.new_id,
            pds.stat_date,
            pds.berthed_count,
            pds.anchored_waiting_count,
            pds.avg_wait_hours,
            pds.utilization_pct,
            pds.updated_at
        FROM port_daily_stats pds
        JOIN _port_dedup_map m ON m.old_id = pds.port_id
        ON CONFLICT (port_id, stat_date) DO UPDATE
        SET
            berthed_count = CASE
                WHEN (EXCLUDED.berthed_count + EXCLUDED.anchored_waiting_count)
                   > (port_daily_stats.berthed_count + port_daily_stats.anchored_waiting_count)
                THEN EXCLUDED.berthed_count ELSE port_daily_stats.berthed_count END,
            anchored_waiting_count = CASE
                WHEN (EXCLUDED.berthed_count + EXCLUDED.anchored_waiting_count)
                   > (port_daily_stats.berthed_count + port_daily_stats.anchored_waiting_count)
                THEN EXCLUDED.anchored_waiting_count ELSE port_daily_stats.anchored_waiting_count END,
            avg_wait_hours = COALESCE(port_daily_stats.avg_wait_hours, EXCLUDED.avg_wait_hours),
            utilization_pct = GREATEST(
                COALESCE(port_daily_stats.utilization_pct, 0),
                COALESCE(EXCLUDED.utilization_pct, 0)
            ),
            updated_at = GREATEST(port_daily_stats.updated_at, EXCLUDED.updated_at)
    """)

    op.execute("""
        DELETE FROM port_daily_stats pds
        USING _port_dedup_map m
        WHERE pds.port_id = m.old_id
    """)

    op.execute("""
        DELETE FROM ports p
        USING _port_dedup_map m
        WHERE p.id = m.old_id
    """)

    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_ports_name ON ports (name)")

    # ------------------------------------------------------------------
    # 2. Clear corrupted drafts (< 1.0 m or > 25.5 m) — never fabricate
    # ------------------------------------------------------------------
    op.execute("""
        UPDATE vessels
        SET
            draft = NULL,
            min_draft = NULL,
            max_draft = NULL,
            cargo_status = 'unknown'
        WHERE (draft IS NOT NULL AND (draft < 1.0 OR draft > 25.5))
           OR (min_draft IS NOT NULL AND min_draft < 1.0)
           OR (max_draft IS NOT NULL AND max_draft < 2.0)
    """)

    # ------------------------------------------------------------------
    # 3. Normalize historical avg_wait_hours = 0.0 -> NULL when no ships waiting
    # ------------------------------------------------------------------
    op.execute("""
        UPDATE port_daily_stats
        SET avg_wait_hours = NULL
        WHERE anchored_waiting_count = 0
          AND avg_wait_hours = 0.0
    """)

    # ------------------------------------------------------------------
    # 4. Add PostGIS berth & anchorage MultiPolygon columns + seed top 11 ports
    # ------------------------------------------------------------------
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
    op.execute("DROP INDEX IF EXISTS uq_ports_name")
