"""Recalculate historical port_daily_stats using PostGIS berth/anchorage polygons.

Replays each historical UTC day (`stat_date < CURRENT_DATE`, last 90 days) for
all polygon-mapped ports from `vessel_positions` using the exact same rules as
`VesselStateClassifier`:
  - Small-craft exclusion (`length < 60 m` unless `dwt >= 3,000 t`)
  - 6-hour non-dark recency window `[T_d - 6h, T_d)` at end of UTC day `d`
  - Deterministic berth-over-anchorage priority (`ST_Covers`, `ORDER BY p.id ASC`)
  - Exact contiguous waiting-run entry time (resetting on non-waiting state or >6h AIS gap)
  - Rolling 90-day peak `utilization_pct` recomputation (including today)

Idempotent: running `upgrade()` multiple times produces the exact same rows.

Revision ID: recalculate_port_daily_stats
Revises: add_port_zone_polygons
Create Date: 2026-12-03
"""

from datetime import datetime, timedelta, timezone
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = "recalculate_port_daily_stats"
down_revision: Union[str, None] = "add_port_zone_polygons"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Must stay identical to VesselStateClassifier & port_zones constants
DARK_AGE_HOURS = 6.0
WAIT_LOOKBACK_DAYS = 14
MIN_COMMERCIAL_TANKER_LENGTH_M = 60.0
MIN_COMMERCIAL_TANKER_DWT = 3000.0


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Discover all historical UTC dates already present for polygon-mapped ports
    #    (strictly before today UTC; today's counts are maintained live by VesselStateClassifier).
    dates = [
        row[0]
        for row in conn.execute(
            text("""
                SELECT DISTINCT pds.stat_date
                FROM port_daily_stats pds
                JOIN ports p ON p.id = pds.port_id
                WHERE (p.berth_boundary IS NOT NULL OR p.anchorage_boundary IS NOT NULL)
                  AND pds.stat_date < (NOW() AT TIME ZONE 'UTC')::date
                  AND pds.stat_date >= ((NOW() AT TIME ZONE 'UTC')::date - INTERVAL '90 days')
                ORDER BY pds.stat_date ASC
            """)
        ).all()
    ]

    # 2. Replay each historical UTC day independently (keeps TimescaleDB scans
    #    bounded to a single 6-hour chunk slice per day).
    for stat_date in dates:
        win_end = datetime(
            stat_date.year, stat_date.month, stat_date.day, tzinfo=timezone.utc
        ) + timedelta(days=1)
        win_start = win_end - timedelta(hours=DARK_AGE_HOURS)
        wait_start = win_end - timedelta(days=WAIT_LOOKBACK_DAYS)

        conn.execute(
            text("""
                WITH poly_ports AS (
                    SELECT id, berth_boundary, anchorage_boundary
                    FROM ports
                    WHERE berth_boundary IS NOT NULL OR anchorage_boundary IS NOT NULL
                ),
                latest_pos AS (
                    SELECT DISTINCT ON (vp.mmsi)
                        vp.mmsi,
                        vp.time,
                        vp.latitude,
                        vp.longitude,
                        COALESCE(vp.speed, 0.0) AS spd
                    FROM vessel_positions vp
                    JOIN vessels v ON v.mmsi = vp.mmsi
                    WHERE vp.time >= :win_start
                      AND vp.time < :win_end
                      AND NOT (
                          v.length IS NOT NULL
                          AND v.length > 0
                          AND v.length < :min_len
                          AND COALESCE(v.dwt, 0.0) < :min_dwt
                      )
                    ORDER BY vp.mmsi, vp.time DESC
                ),
                latest_nav AS (
                    SELECT DISTINCT ON (vp.mmsi)
                        vp.mmsi,
                        vp.nav_status
                    FROM vessel_positions vp
                    WHERE vp.time >= :win_start
                      AND vp.time < :win_end
                      AND vp.nav_status IS NOT NULL
                    ORDER BY vp.mmsi, vp.time DESC
                ),
                matched_vessels AS (
                    SELECT DISTINCT ON (lp.mmsi)
                        lp.mmsi,
                        p.id AS port_id,
                        CASE
                            WHEN p.berth_boundary IS NOT NULL
                                 AND ST_Covers(
                                     p.berth_boundary,
                                     ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                                 )
                                 AND (COALESCE(ln.nav_status, -1) = 5 OR lp.spd <= 0.5)
                            THEN 'at_port'
                            WHEN (
                                (p.berth_boundary IS NOT NULL AND ST_Covers(
                                    p.berth_boundary,
                                    ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                                ))
                                OR
                                (p.anchorage_boundary IS NOT NULL AND ST_Covers(
                                    p.anchorage_boundary,
                                    ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                                ))
                            )
                                 AND lp.spd <= 1.5
                            THEN 'anchored_waiting'
                            ELSE NULL
                        END AS state
                    FROM latest_pos lp
                    LEFT JOIN latest_nav ln ON ln.mmsi = lp.mmsi
                    JOIN poly_ports p
                      ON (p.berth_boundary IS NOT NULL AND ST_Covers(
                              p.berth_boundary,
                              ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                          ))
                      OR (p.anchorage_boundary IS NOT NULL AND ST_Covers(
                              p.anchorage_boundary,
                              ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                          ))
                    ORDER BY
                        lp.mmsi,
                        CASE
                            WHEN p.berth_boundary IS NOT NULL AND ST_Covers(
                                p.berth_boundary,
                                ST_SetSRID(ST_MakePoint(lp.longitude, lp.latitude), 4326)
                            ) THEN 0 ELSE 1
                        END ASC,
                        p.id ASC
                ),
                waiting_vessels AS (
                    SELECT mmsi, port_id
                    FROM matched_vessels
                    WHERE state = 'anchored_waiting'
                ),
                waiting_track AS (
                    SELECT
                        wv.mmsi,
                        wv.port_id,
                        vp.time,
                        LAG(vp.time) OVER (PARTITION BY wv.mmsi ORDER BY vp.time) AS prev_time,
                        (
                            (
                                (p.berth_boundary IS NOT NULL AND ST_Covers(
                                    p.berth_boundary,
                                    ST_SetSRID(ST_MakePoint(vp.longitude, vp.latitude), 4326)
                                ))
                                OR
                                (p.anchorage_boundary IS NOT NULL AND ST_Covers(
                                    p.anchorage_boundary,
                                    ST_SetSRID(ST_MakePoint(vp.longitude, vp.latitude), 4326)
                                ))
                            )
                            AND COALESCE(vp.speed, 0.0) <= 1.5
                            AND NOT (
                                p.berth_boundary IS NOT NULL
                                AND ST_Covers(
                                    p.berth_boundary,
                                    ST_SetSRID(ST_MakePoint(vp.longitude, vp.latitude), 4326)
                                )
                                AND (COALESCE(vp.nav_status, -1) = 5 OR COALESCE(vp.speed, 0.0) <= 0.5)
                            )
                        ) AS is_waiting
                    FROM waiting_vessels wv
                    JOIN poly_ports p ON p.id = wv.port_id
                    JOIN vessel_positions vp
                      ON vp.mmsi = wv.mmsi
                     AND vp.time >= :wait_start
                     AND vp.time < :win_end
                ),
                waiting_breaks AS (
                    SELECT
                        mmsi,
                        port_id,
                        MAX(
                            CASE
                                WHEN NOT is_waiting THEN time
                                WHEN prev_time IS NOT NULL
                                     AND EXTRACT(EPOCH FROM (time - prev_time)) > (:dark_hours * 3600.0)
                                THEN prev_time
                                ELSE NULL
                            END
                        ) AS last_break_time
                    FROM waiting_track
                    GROUP BY mmsi, port_id
                ),
                waiting_durations AS (
                    SELECT
                        wt.mmsi,
                        wt.port_id,
                        GREATEST(
                            0.0,
                            EXTRACT(EPOCH FROM (:win_end - MIN(wt.time))) / 3600.0
                        ) AS wait_hours
                    FROM waiting_track wt
                    JOIN waiting_breaks wb
                      ON wb.mmsi = wt.mmsi AND wb.port_id = wt.port_id
                    WHERE wt.is_waiting
                      AND (wb.last_break_time IS NULL OR wt.time > wb.last_break_time)
                    GROUP BY wt.mmsi, wt.port_id
                ),
                port_agg AS (
                    SELECT
                        p.id AS port_id,
                        COUNT(mv.mmsi) FILTER (WHERE mv.state = 'at_port') AS berthed_count,
                        COUNT(mv.mmsi) FILTER (WHERE mv.state = 'anchored_waiting') AS anchored_waiting_count,
                        ROUND(AVG(wd.wait_hours)::numeric, 2) AS avg_wait_hours
                    FROM poly_ports p
                    LEFT JOIN matched_vessels mv
                      ON mv.port_id = p.id
                     AND mv.state IS NOT NULL
                    LEFT JOIN waiting_durations wd
                      ON wd.port_id = p.id
                     AND wd.mmsi = mv.mmsi
                     AND mv.state = 'anchored_waiting'
                    GROUP BY p.id
                )
                UPDATE port_daily_stats pds
                SET
                    berthed_count = pa.berthed_count,
                    anchored_waiting_count = pa.anchored_waiting_count,
                    avg_wait_hours = CASE
                        WHEN pa.anchored_waiting_count > 0 THEN pa.avg_wait_hours::double precision
                        ELSE NULL
                    END,
                    updated_at = NOW()
                FROM port_agg pa
                WHERE pds.port_id = pa.port_id
                  AND pds.stat_date = :stat_date
            """),
            {
                "stat_date": stat_date,
                "win_start": win_start,
                "win_end": win_end,
                "wait_start": wait_start,
                "min_len": MIN_COMMERCIAL_TANKER_LENGTH_M,
                "min_dwt": MIN_COMMERCIAL_TANKER_DWT,
                "dark_hours": DARK_AGE_HOURS,
            },
        )

    # 3. Recompute rolling 90-day peak utilization_pct across all dates (including today)
    #    for polygon-mapped ports so today's fullness uses the clean polygon-based peak.
    conn.execute(
        text("""
            WITH peaks AS (
                SELECT
                    pds.port_id,
                    pds.stat_date,
                    (pds.berthed_count + pds.anchored_waiting_count) AS total_cnt,
                    GREATEST(
                        1,
                        MAX(pds.berthed_count + pds.anchored_waiting_count) OVER (
                            PARTITION BY pds.port_id
                            ORDER BY pds.stat_date
                            RANGE BETWEEN INTERVAL '90 days' PRECEDING AND CURRENT ROW
                        )
                    ) AS rolling_peak
                FROM port_daily_stats pds
                JOIN ports p ON p.id = pds.port_id
                WHERE p.berth_boundary IS NOT NULL OR p.anchorage_boundary IS NOT NULL
            )
            UPDATE port_daily_stats pds
            SET
                utilization_pct = ROUND(
                    LEAST(100.0, (peaks.total_cnt::numeric / peaks.rolling_peak::numeric) * 100.0),
                    1
                )::double precision,
                updated_at = NOW()
            FROM peaks
            WHERE pds.port_id = peaks.port_id
              AND pds.stat_date = peaks.stat_date
        """)
    )


def downgrade() -> None:
    # Data-only recalculation; no schema changes to revert.
    pass
