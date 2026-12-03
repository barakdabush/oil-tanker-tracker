-- Safe, idempotent production cleanup for:
--   1. Deduplicating the `ports` table (remapping all FKs to canonical MIN(id) per name)
--      and adding a UNIQUE index on ports(name) to prevent future re-seeding duplicates.
--   2. Clearing corrupted AIS draft values (< 1.0 m) caused by the historical draft/10 bug,
--      so live AIS StaticData broadcasts repopulate clean source meters without fabrication.
--   3. Normalizing historical port_daily_stats where anchored_waiting_count = 0 had avg_wait_hours = 0.0 -> NULL.
--
-- IMPORTANT: Deploy the fixed `ais_ingestion.py` (with `sanitize_ais_draft`) BEFORE running Part 2,
-- otherwise new incoming AIS messages would re-inject divided drafts.
--
-- Usage (inside Postgres container / psql):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/scripts/cleanup_ports_and_drafts.sql

BEGIN;

-- ============================================================================
-- PART 1: Deduplicate `ports` (keep lowest id per port name)
-- ============================================================================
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
WHERE p.id <> canon.keep_id;

-- Remap vessels.current_port_id
UPDATE vessels v
SET current_port_id = m.new_id
FROM _port_dedup_map m
WHERE v.current_port_id = m.old_id;

-- Remap vessel_state_history.port_id
UPDATE vessel_state_history h
SET port_id = m.new_id
FROM _port_dedup_map m
WHERE h.port_id = m.old_id;

-- Remap cargo_events.port_id
UPDATE cargo_events c
SET port_id = m.new_id
FROM _port_dedup_map m
WHERE c.port_id = m.old_id;

-- Merge port_daily_stats: keep the row with higher total vessel count if both old & new exist for a date
INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count, avg_wait_hours, utilization_pct, updated_at)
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
    utilization_pct = GREATEST(COALESCE(port_daily_stats.utilization_pct, 0), COALESCE(EXCLUDED.utilization_pct, 0)),
    updated_at = GREATEST(port_daily_stats.updated_at, EXCLUDED.updated_at);

DELETE FROM port_daily_stats pds
USING _port_dedup_map m
WHERE pds.port_id = m.old_id;

-- Delete duplicate port rows
DELETE FROM ports p
USING _port_dedup_map m
WHERE p.id = m.old_id;

-- Prevent future duplicate port inserts
CREATE UNIQUE INDEX IF NOT EXISTS uq_ports_name ON ports (name);


-- ============================================================================
-- PART 2: Clear corrupted draft values (< 1.0 m) — never fabricate, let AIS repopulate
-- ============================================================================
-- Any tanker with draft < 1.0m or min_draft < 1.0m or max_draft < 2.0m was corrupted
-- by the old MaximumStaticDraught / 10.0 bug. Reset to NULL / 'unknown' so incoming
-- ShipStaticData messages repopulate genuine source meters cleanly.
UPDATE vessels
SET
    draft = NULL,
    min_draft = NULL,
    max_draft = NULL,
    cargo_status = 'unknown'
WHERE (draft IS NOT NULL AND (draft < 1.0 OR draft > 25.5))
   OR (min_draft IS NOT NULL AND min_draft < 1.0)
   OR (max_draft IS NOT NULL AND max_draft < 2.0);


-- ============================================================================
-- PART 3: Normalize port_daily_stats avg_wait_hours when anchored_waiting_count = 0
-- ============================================================================
UPDATE port_daily_stats
SET avg_wait_hours = NULL
WHERE anchored_waiting_count = 0
  AND avg_wait_hours = 0.0;

COMMIT;

-- Verification summary (read-only)
SELECT
    (SELECT COUNT(*) FROM ports) AS total_ports,
    (SELECT COUNT(DISTINCT name) FROM ports) AS unique_port_names,
    (SELECT COUNT(*) FROM vessels WHERE draft IS NOT NULL AND draft < 1.0) AS remaining_corrupted_drafts,
    (SELECT COUNT(*) FROM port_daily_stats WHERE anchored_waiting_count = 0 AND avg_wait_hours = 0) AS remaining_zero_wait_pds;
