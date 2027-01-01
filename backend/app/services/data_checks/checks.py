"""The list of data checks. To add one, add an entry to CHECKS and a test case (docs/data-checks.md).

The query of a check returns the BAD rows; no rows means the check passed. It runs read-only, in UTC,
with a time limit. The first columns should tell which row is bad, as they are shown in the issue.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import BigInteger, and_, literal_column
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import aliased

from app.config import settings
from app.models import CargoEvent, Vessel
from app.services.hormuz_now_ingestion import SYNTHETIC_MMSI_BASE
from app.services.port_code_links import PORTS_WITHOUT_A_CODE
from app.services.sanctions_lists import LISTINGS
from app.services.ship_records import is_latest_record, of_shown_ship
from app.utils.cargo import _HULL_DWT_CORRECTION, BARRELS_PER_M3, MAX_HULL_MISMATCH
from app.utils.mmsi_mid import MAX_ASPECT_RATIO, MIN_ASPECT_RATIO
from app.utils.geo import (
    EARTH_RADIUS_KM,
    MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
    NAUTICAL_MILE_KM,
    NULL_ISLAND_EPSILON_DEG,
)
from app.utils.mmsi_mid import has_valid_imo
from app.utils.port_zones import RIVER_CALLSIGN, RIVER_MIDS, commercial_tanker_filter


@dataclass(frozen=True)
class Group:
    """When a check runs, how long it may take and how many clean runs close its issue."""

    name: str
    every: timedelta
    timeout_s: int
    passes_to_close: int


# Checks only rows that are new since its last run: the query must use :since and :until.
# One clean window says little, so an issue closes after a clean hour.
NEW_ROWS = Group("every 15 minutes", timedelta(minutes=15), timeout_s=5, passes_to_close=4)
HOURLY = Group("hourly", timedelta(hours=1), timeout_s=5, passes_to_close=1)
# May take longer: it reads a whole day of positions, or joins whole tables, while few people use the app
NIGHTLY = Group("nightly", timedelta(days=1), timeout_s=20, passes_to_close=1)

WARNING, CRITICAL = "warning", "critical"  # critical opens an issue after the first failed run, warning after two


@dataclass(frozen=True)
class DataCheck:
    name: str
    group: Group
    severity: str
    description: str  # plain words, shown in the issue
    sql: str


def _as_sql(condition) -> str:
    return str(condition.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


_LISTINGS = f"({_as_sql(LISTINGS.element)})"  # Of all sanctions lists

# For queries FROM vessels without an alias
_SHOWN = _as_sql(and_(commercial_tanker_filter(Vessel), is_latest_record(Vessel)))
_COUNTED = _as_sql(and_(Vessel.ship_type.in_(settings.AIS_TANKER_TYPES), commercial_tanker_filter(Vessel), is_latest_record(Vessel)))

_LONGEST_TANKER_M = 460  # Seawise Giant, the longest ever, was 458 m
_FASTEST_FISHING_KN = 7  # Inland barges leave the status on 'fishing' by mistake, in harbour and on the way
_MIN_JUMP_KM = 25
_MAX_SHIPS_FAR_INLAND = 5  # 3 on 27 December 2026: two barges without a river call sign, and one ship with an IMO number
_MAX_RIVER_CALLSIGNS = 10  # 1 on 27 December 2026. A known weight keeps such a ship visible, and that weight can be wrong
_LIGHTEST_OIL_T_PER_M3 = 0.74  # Light condensate: the most barrels a tonne of deadweight can hold
_MOST_BARRELS_PER_DWT = round(BARRELS_PER_M3 / _LIGHTEST_OIL_T_PER_M3, 1)
_MAX_SHIPS_JUMPING = 5  # A few per run are normal: GPS jamming, and ships coming back from it

# estimate_dwt_from_dimensions() in SQL, for hulls it accepts
_HULL_LENGTH = "GREATEST(length, beam)"
_HULL_BEAM = f"CASE WHEN beam > 0 AND LEAST(length, beam) BETWEEN 8 AND 80 THEN LEAST(length, beam) ELSE {_HULL_LENGTH} / 6 END"
_HULL_FACTOR = " ".join(
    f"WHEN {_HULL_LENGTH} < {limit} THEN {factor}" for limit, factor in _HULL_DWT_CORRECTION[:-1]
)
_HULL_DWT = (
    f"LEAST(450000, GREATEST(500, 0.045 * {_HULL_LENGTH} ^ 2 * ({_HULL_BEAM}) "
    f"* CASE {_HULL_FACTOR} ELSE {_HULL_DWT_CORRECTION[-1][1]} END))"
)
_JUDGED_HULL_DWT = (
    f"(SELECT {_HULL_DWT} FROM (SELECT vessels.length, CASE WHEN GREATEST(vessels.length, vessels.beam) "
    f"BETWEEN {MIN_ASPECT_RATIO} * LEAST(vessels.length, vessels.beam) AND {MAX_ASPECT_RATIO} * LEAST(vessels.length, vessels.beam) "
    "THEN vessels.beam END AS beam) AS size)"
)


def _valid_imo(imo_column: str) -> str:
    """Garbled numbers such as 20 are shared by ships that have nothing in common."""
    return f"({_as_sql(has_valid_imo(literal_column(imo_column, BigInteger)))})"


def _km(lat: str, lon: str, other_lat: str, other_lon: str) -> str:
    """haversine_km() in SQL."""
    return (
        f"2 * {EARTH_RADIUS_KM} * asin(sqrt(LEAST(1.0, sin(radians({lat} - {other_lat}) / 2) ^ 2 "
        f"+ cos(radians({other_lat})) * cos(radians({lat})) * sin(radians({lon} - {other_lon}) / 2) ^ 2)))"
    )


def _near(table: str, km: float) -> str:
    """Whether STS event ``e`` is closer than this to a port of the table. The latitude is only there for speed."""
    return (
        f"EXISTS (SELECT 1 FROM {table} p WHERE p.latitude BETWEEN e.lat - {km / 100} AND e.lat + {km / 100} "
        f"AND {_km('e.lat', 'e.lon', 'p.latitude', 'p.longitude')} < {km})"
    )


_partner = aliased(Vessel, name="partner")
# load_valid_sts_events() in SQL for STS event ``e``: stored events that it leaves out are never shown or counted.
# Not copied, because they compare many events or names: spoofing bursts, and two ships with the same name
_STS_SHOWN = f"""(
    (SELECT count(*) FROM vessels AS partner WHERE partner.mmsi IN (e.vessel_a_mmsi, e.vessel_b_mmsi)
       AND NOT ({_as_sql(commercial_tanker_filter(_partner))}
                AND NOT (partner.mmsi >= {SYNTHETIC_MMSI_BASE} AND partner.last_lat IS NULL))) = 0
    AND (e.detection_rule IS NOT DISTINCT FROM 'anchorage' OR e.lat IS NULL OR e.lon IS NULL OR NOT (
        {_near("(SELECT latitude, longitude FROM unlocode_ports WHERE NOT is_anchorage)", settings.STS_UNLOCODE_PORT_DISTANCE_KM)}
        OR {_near("ports", settings.STS_PORT_DISTANCE_KM)}
        OR EXISTS (SELECT 1 FROM ports p, ST_SetSRID(ST_MakePoint(e.lon, e.lat), 4326) AS place
                   WHERE ST_Contains(p.berth_boundary, place) OR ST_Contains(p.anchorage_boundary, place))))
)"""


def _of_shown_sts_events(query: str, *id_columns: str) -> str:
    """The rows of ``query`` whose STS events are all shown. Looked up last, for the few rows that were found."""
    shown = " AND ".join(
        f"(found.{column} IS NULL OR EXISTS (SELECT 1 FROM sts_events e WHERE e.id = found.{column} AND {_STS_SHOWN}))"
        for column in id_columns
    )
    return f"WITH found AS MATERIALIZED ({query}) SELECT * FROM found WHERE {shown}"


# Last 2 days: an event keeps its flag when the list changes later
_RECENT_STS_SHIPS = """
    SELECT e.id AS event_id, e.end_time, e.sanctioned_vessel, ship.mmsi
    FROM sts_events e, unnest(ARRAY[e.vessel_a_mmsi, e.vessel_b_mmsi]) AS ship(mmsi)
    WHERE e.end_time > now() - interval '2 days' AND e.status <> 'dismissed'
"""

# (what, newest value, oldest it may be). Positions, transits, prices, PortWatch and the sanctions list are
# also watched by /api/system/health, but by the time of the last fetch and not by what it brought.
_PIPELINES = (
    # Weekly, published 5 days after the date of the report, or later around holidays
    ("EIA crude stocks", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE eia_crude_stocks_kbbl IS NOT NULL", "16 days"),
    ("EIA Cushing stocks", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE eia_cushing_stocks_kbbl IS NOT NULL", "16 days"),
    ("EIA strategic reserve", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE eia_spr_stocks_kbbl IS NOT NULL", "16 days"),
    ("EIA refinery use", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE eia_refinery_util_pct IS NOT NULL", "16 days"),
    ("EIA crude exports", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE eia_crude_exports_kbd IS NOT NULL", "16 days"),
    ("CFTC positions", "SELECT max(report_date) FROM oil_fundamentals_weekly WHERE cftc_mm_net IS NOT NULL", "16 days"),
    # Trading days, so a long weekend is normal
    ("Brent price", "SELECT max(price_date) FROM oil_prices WHERE brent_close_usd IS NOT NULL", "6 days"),
    ("WTI price", "SELECT max(price_date) FROM oil_prices WHERE wti_close_usd IS NOT NULL", "6 days"),
    ("market indicators", "SELECT max(date) FROM oil_macro_daily WHERE dxy_close IS NOT NULL", "6 days"),
    ("daily market bars", "SELECT max(bar_date) FROM market_bars_daily", "6 days"),
    ("strait risk", "SELECT max(date) FROM strait_risk_daily WHERE hormuz_crisis_pressure IS NOT NULL", "3 days"),
    ("PortWatch straits", "SELECT max(date) FROM portwatch_chokepoint_daily", "18 days"),
    ("chokepoint passages", "SELECT max(passed_at) FROM chokepoint_passages", "3 hours"),
    ("PortWatch ports", "SELECT max(date) FROM portwatch_port_daily", "18 days"),
    ("news", "SELECT max(fetched_at) FROM news_articles", "12 hours"),
    ("oil on water", "SELECT max(time) FROM oil_on_water_snapshots", "2 hours"),
    ("oil flow", "SELECT max(time) FROM oil_flow_estimates", "14 hours"),
    ("coverage by day", "SELECT max(updated_at) FROM data_coverage_daily", "2 hours"),
    ("port queues", "SELECT max(updated_at) FROM port_daily_stats", "2 hours"),
    ("ships heading to ports", "SELECT max(updated_at) FROM port_inbound_daily", "2 hours"),
    ("AIS coverage map", "SELECT max(updated_at) FROM ais_coverage_cells", "4 hours"),
    ("ship schedules", "SELECT max(evaluated_at) FROM vessel_schedules", "2 hours"),
    ("AIS gaps", "SELECT max(created_at) FROM ais_gaps", "6 hours"),
    ("port calls", "SELECT max(created_at) FROM port_calls", "1 day"),
    ("cargo events", "SELECT max(created_at) FROM cargo_events", "3 days"),
    ("STS events", "SELECT max(created_at) FROM sts_events", "3 days"),
)

# (table, day column, last day that must be there)
_DAILY_TABLES = (
    ("oil_market_snapshots", "snapshot_date", "current_date - 1"),
    ("data_coverage_daily", "stat_date", "current_date - 1"),
    ("port_daily_stats", "stat_date", "current_date - 1"),
    ("port_inbound_daily", "stat_date", "current_date - 1"),
    ("port_presence_daily", "stat_date", "current_date - 1"),
    ("strait_risk_daily", "date", "current_date - 1"),
    ("fleet_movement_daily", "day", "current_date - 1"),
    ("oil_on_water_snapshots", "time::date", "current_date - 1"),
    # Published a week or more late, so only holes count
    ("portwatch_chokepoint_daily", "date", "(SELECT max(date) FROM portwatch_chokepoint_daily)"),
    ("portwatch_port_daily", "date", "(SELECT max(date) FROM portwatch_port_daily)"),
)

# (table, its column that holds the MMSI of a ship)
_SHIP_REFERENCES = (
    ("ais_gaps", "mmsi"),
    ("sts_events", "vessel_a_mmsi"),
    ("sts_events", "vessel_b_mmsi"),
    ("cargo_events", "mmsi"),
    ("port_calls", "mmsi"),
    ("port_berthings", "mmsi"),
    ("vessel_state_history", "mmsi"),
    ("vessel_schedules", "mmsi"),
)

CHECKS: tuple[DataCheck, ...] = (
    DataCheck(
        "positions_impossible_place", NEW_ROWS, CRITICAL,
        "A stored ship position is off the globe, or exactly at 0, 0. Such reports should be refused on arrival.",
        f"""
        SELECT mmsi, time, latitude, longitude, source FROM vessel_positions
        WHERE time > :since AND time <= :until
          AND (latitude NOT BETWEEN -90 AND 90 OR longitude NOT BETWEEN -180 AND 180
               OR (abs(latitude) < {NULL_ISLAND_EPSILON_DEG} AND abs(longitude) < {NULL_ISLAND_EPSILON_DEG}))
        """,
    ),
    DataCheck(
        "positions_in_the_future", HOURLY, WARNING,
        "A stored ship position has a time that has not come yet, so it hides the real last position of the ship.",
        """
        SELECT mmsi, time, latitude, longitude, source FROM vessel_positions
        WHERE time > now() + interval '10 minutes'
        """,
    ),
    DataCheck(
        "positions_impossible_speed", NEW_ROWS, WARNING,
        f"A stored speed is below 0 or above {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS:.0f} knots, which no tanker reaches. "
        "102.3 is the AIS code for 'speed not available' and is not a speed.",
        f"""
        SELECT mmsi, time, speed, source FROM vessel_positions
        WHERE time > :since AND time <= :until AND speed NOT BETWEEN 0 AND {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS}
        """,
    ),
    DataCheck(
        "positions_impossible_jump", NEW_ROWS, WARNING,
        f"More than {_MAX_SHIPS_JUMPING} ships moved over {_MIN_JUMP_KM} km faster than "
        f"{MAX_PLAUSIBLE_TANKER_SPEED_KNOTS:.0f} knots between two stored positions. A few are normal, because of GPS "
        "jamming. Many mean that wrong positions get past the filter, or that two ships share one MMSI.",
        f"""
        WITH moves AS (
            SELECT new.mmsi, new.time, old.time AS time_before, new.latitude, new.longitude, new.source,
                   {_km("new.latitude", "new.longitude", "old.latitude", "old.longitude")} AS km,
                   GREATEST(extract(epoch FROM new.time - old.time), 1) / 3600 AS hours
            FROM vessel_positions new
            CROSS JOIN LATERAL (
                SELECT time, latitude, longitude FROM vessel_positions
                WHERE mmsi = new.mmsi AND time < new.time AND time > new.time - interval '1 day'
                  AND time > CAST(:since AS timestamptz) - interval '1 day'
                ORDER BY time DESC LIMIT 1
            ) old
            WHERE new.time > :since AND new.time <= :until
        ), jumps AS (
            SELECT DISTINCT ON (mmsi) mmsi, time, time_before, round(km::numeric) AS km,
                   round((km / {NAUTICAL_MILE_KM} / hours)::numeric) AS knots, latitude, longitude, source
            FROM moves
            WHERE km > {_MIN_JUMP_KM} AND km / {NAUTICAL_MILE_KM} / hours > {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS}
            ORDER BY mmsi, time
        )
        SELECT * FROM jumps WHERE (SELECT count(*) FROM jumps) > {_MAX_SHIPS_JUMPING}
        """,
    ),
    DataCheck(
        "ship_counted_twice", HOURLY, WARNING,
        "Two records with the same IMO number, so one ship, are both counted in the fleet and in the oil on water. "
        "The older one should point to the newer one (superseded_by_mmsi). Rarely two ships send the same number.",
        f"""
        SELECT imo, count(*) AS records, array_agg(mmsi ORDER BY last_seen DESC) AS mmsis,
               array_agg(name ORDER BY last_seen DESC) AS names, array_agg(length ORDER BY last_seen DESC) AS lengths
        FROM vessels
        WHERE {_valid_imo("imo")} AND last_seen > now() - interval '7 days' AND {_COUNTED}
        GROUP BY imo HAVING count(*) > 1
        """,
    ),
    DataCheck(
        "replaced_record_points_wrong", HOURLY, WARNING,
        "A ship record says it was replaced by a record that does not exist, is itself, or was replaced too. "
        "Such a ship can drop out of every count.",
        """
        SELECT old.mmsi, old.name, old.superseded_by_mmsi, new.superseded_by_mmsi AS which_was_replaced_by
        FROM vessels old LEFT JOIN vessels new ON new.mmsi = old.superseded_by_mmsi
        WHERE old.superseded_by_mmsi IS NOT NULL AND (new.mmsi IS NULL OR new.superseded_by_mmsi IS NOT NULL)
        """,
    ),
    DataCheck(
        "sts_same_pair_twice", HOURLY, WARNING,
        "Two ship-to-ship events of the same two ships overlap in time, so one meeting is listed and counted twice.",
        _of_shown_sts_events(f"""
        WITH pairs AS (
            SELECT e.id, COALESCE(e.meeting_id, e.id) AS meeting, e.start_time, COALESCE(e.end_time, e.start_time) AS end_time,
                   LEAST(ship.a, ship.b) AS ship_1, GREATEST(ship.a, ship.b) AS ship_2
            FROM sts_events e
            LEFT JOIN vessels old_a ON old_a.mmsi = e.vessel_a_mmsi AND old_a.superseded_surely
            LEFT JOIN vessels old_b ON old_b.mmsi = e.vessel_b_mmsi AND old_b.superseded_surely
            CROSS JOIN LATERAL (SELECT COALESCE(old_a.superseded_by_mmsi, e.vessel_a_mmsi) AS a,
                                       COALESCE(old_b.superseded_by_mmsi, e.vessel_b_mmsi) AS b) ship
            WHERE e.start_time > now() - interval '30 days' AND e.status <> 'dismissed'
        )
        SELECT x.ship_1, x.ship_2, x.start_time, x.end_time, y.start_time AS other_start, y.end_time AS other_end,
               x.id, y.id AS other_id
        FROM pairs x JOIN pairs y ON y.ship_1 = x.ship_1 AND y.ship_2 = x.ship_2 AND y.id > x.id
            AND y.meeting <> x.meeting AND y.start_time <= x.end_time AND x.start_time <= y.end_time
        """, "id", "other_id"),
    ),
    DataCheck(
        "sts_ship_with_itself", HOURLY, WARNING,
        "A ship-to-ship event of the last 30 days is between two records of one ship, so no oil can have moved.",
        _of_shown_sts_events(f"""
        SELECT e.id, e.vessel_a_mmsi, e.vessel_b_mmsi, a.name AS name_a, b.name AS name_b, a.imo, e.start_time
        FROM sts_events e
        LEFT JOIN vessels a ON a.mmsi = e.vessel_a_mmsi
        LEFT JOIN vessels b ON b.mmsi = e.vessel_b_mmsi
        WHERE e.start_time > now() - interval '30 days' AND e.status <> 'dismissed'
          AND (e.vessel_a_mmsi = e.vessel_b_mmsi OR (a.imo = b.imo AND {_valid_imo("a.imo")})
               OR (a.superseded_by_mmsi = b.mmsi AND a.superseded_surely)
               OR (b.superseded_by_mmsi = a.mmsi AND b.superseded_surely))
        """, "id"),
    ),
    DataCheck(
        "sts_draft_counted_twice", HOURLY, WARNING,
        "One draft change of a ship gave barrels to two different meetings within 48 hours, or a meeting whose draft "
        "change is shared with another one still has its own barrels. Two equal real changes are possible, but rare.",
        _of_shown_sts_events(f"""
        WITH ships AS (
            SELECT e.id, COALESCE(e.meeting_id, e.id) AS meeting, e.draft_basis AS basis, e.start_time,
                   e.estimated_volume_barrels AS barrels, ship.mmsi, ship.change
            FROM sts_events e, LATERAL (VALUES (e.vessel_a_mmsi, e.vessel_a_draft_change),
                                               (e.vessel_b_mmsi, e.vessel_b_draft_change)) AS ship(mmsi, change)
            WHERE e.start_time > now() - interval '30 days' AND e.status <> 'dismissed'
              AND e.estimated_volume_barrels > 0
        )
        SELECT x.mmsi, x.change, x.start_time, y.start_time AS other_start, x.barrels, y.barrels AS other_barrels,
               x.id, y.id AS other_id
        FROM ships x JOIN ships y ON y.mmsi = x.mmsi AND y.change = x.change AND y.id > x.id
            AND y.start_time BETWEEN x.start_time - interval '48 hours' AND x.start_time + interval '48 hours'
        WHERE abs(x.change) >= {settings.STS_MIN_DRAFT_CHANGE_M} AND x.basis = 'own' AND y.basis = 'own'
          AND x.meeting = x.id AND y.meeting = y.id
        UNION ALL
        SELECT mmsi, change, start_time, NULL, barrels, NULL, id, NULL FROM ships WHERE basis = 'shared'
        """, "id", "other_id"),
    ),
    DataCheck(
        "port_cargo_counted_twice", HOURLY, WARNING,
        "One ship has two cargoes at one port whose visits overlap in time, so the same visit counts twice.",
        """
        SELECT x.mmsi, x.port_id, x.arrival_time, x.departure_time, y.arrival_time AS other_arrival,
            y.departure_time AS other_departure
        FROM cargo_events x JOIN cargo_events y ON y.mmsi = x.mmsi AND y.port_id = x.port_id AND y.id > x.id
            AND y.arrival_time <= x.departure_time AND y.departure_time >= x.arrival_time
        WHERE x.departure_time > now() - interval '30 days'
        """,
    ),
    DataCheck(
        "port_calls_overlap", HOURLY, CRITICAL,
        "One ship has two port calls at the same time, at one port or at two. A ship is in one place at a time, so the "
        "stay is stored twice and its cargo may count twice.",
        """
        SELECT x.mmsi, x.port_id, x.arrival_time, x.departure_time, y.port_id AS other_port_id,
               y.arrival_time AS other_arrival, y.departure_time AS other_departure
        FROM port_calls x JOIN port_calls y ON y.mmsi = x.mmsi AND y.id > x.id
            AND y.arrival_time < x.departure_time AND y.departure_time > x.arrival_time
        WHERE x.departure_time > now() - interval '30 days'
        """,
    ),
    DataCheck(
        "cargo_event_without_port_call", HOURLY, WARNING,
        "A cargo event of the last 30 days belongs to no port call, so it counts in the totals while no call explains "
        "it. Only events of the old distance-based detector, from before port calls were stored, may stand alone.",
        """
        SELECT e.id, e.mmsi, e.port_id, e.event_type, e.departure_time, e.estimated_volume_barrels
        FROM cargo_events e
        WHERE e.departure_time > now() - interval '30 days'
          AND e.departure_time > (SELECT min(created_at) + interval '1 day' FROM port_calls)
          AND NOT EXISTS (SELECT 1 FROM port_calls p WHERE p.cargo_event_id = e.id)
        """,
    ),
    DataCheck(
        "cargo_without_drafts", HOURLY, CRITICAL,
        "A loading or discharge stored from a port call lacks the draft before or after, or the drafts go the wrong way "
        "(a loading must leave the ship deeper). Without both drafts there is no evidence of a cargo.",
        """
        SELECT e.id, e.mmsi, e.port_id, e.event_type, e.draft_arrival, e.draft_departure
        FROM cargo_events e JOIN port_calls p ON p.cargo_event_id = e.id
            AND p.arrival_time = e.arrival_time AND p.departure_time = e.departure_time
        WHERE e.departure_time > now() - interval '30 days'
          AND (e.draft_arrival IS NULL OR e.draft_departure IS NULL
               OR (e.event_type = 'loading') <> (e.draft_departure > e.draft_arrival))
        """,
    ),
    DataCheck(
        "cargo_larger_than_hull", HOURLY, CRITICAL,
        f"A cargo of the last 30 days is more barrels than the ship's deadweight could hold even as the lightest oil "
        f"({_MOST_BARRELS_PER_DWT} barrels per tonne). Look at the drafts and at the deadweight.",
        f"""
        SELECT e.id, e.mmsi, v.dwt, round(e.estimated_volume_barrels) AS barrels,
               round(v.dwt * {_MOST_BARRELS_PER_DWT}) AS most_the_hull_holds
        FROM cargo_events e JOIN vessels v ON v.mmsi = e.mmsi
        WHERE e.departure_time > now() - interval '30 days' AND v.dwt > 0
          AND e.estimated_volume_barrels > v.dwt * {_MOST_BARRELS_PER_DWT}
        """,
    ),
    DataCheck(
        "stored_days_cargo_not_recounted", NIGHTLY, WARNING,
        "A stored day of the last 60 days has other cargo totals than a fresh count of its cargo events, so the "
        "history chart shows old numbers. A call recorded late, or replaced, must count its day again.",
        f"""
        WITH counted AS (
            SELECT (created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS events,
                   coalesce(sum(estimated_volume_barrels), 0) AS barrels
            FROM cargo_events
            WHERE created_at >= current_date - 61 AND {_as_sql(of_shown_ship(CargoEvent.mmsi))}
            GROUP BY 1
        )
        SELECT s.snapshot_date, s.cargo_events_24h AS stored_events, coalesce(c.events, 0) AS counted_events,
               round(s.estimated_volume_barrels_24h) AS stored_barrels, round(coalesce(c.barrels, 0)) AS counted_barrels
        FROM oil_market_snapshots s LEFT JOIN counted c ON c.day = s.snapshot_date
        WHERE s.snapshot_date >= current_date - 60 AND s.snapshot_date < current_date - 1
          AND s.snapshot_date > (SELECT min(created_at)::date FROM cargo_events)
          AND (s.cargo_events_24h IS DISTINCT FROM coalesce(c.events, 0)
               OR abs(coalesce(s.estimated_volume_barrels_24h, 0) - coalesce(c.barrels, 0)) > 1)
        """,
    ),
    DataCheck(
        "sanctions_flag_without_listing", HOURLY, CRITICAL,
        "A ship-to-ship event is marked as involving a sanctioned ship, but neither ship is on the US or UK list under any "
        "of its known IMO numbers or MMSIs. That accuses a ship without a reason.",
        _of_shown_sts_events(f"""
        WITH ships AS ({_RECENT_STS_SHIPS} AND e.sanctioned_vessel),
        numbers AS (
            SELECT ships.event_id, known.imo FROM ships
            CROSS JOIN LATERAL (SELECT imo FROM vessels WHERE mmsi = ships.mmsi AND imo > 0
                                UNION SELECT imo FROM vessel_identities WHERE mmsi = ships.mmsi AND imo > 0) known
        ),
        listed AS (
            SELECT n.event_id FROM numbers n JOIN {_LISTINGS} l ON l.imo = n.imo
            UNION SELECT s.event_id FROM ships s JOIN {_LISTINGS} l ON l.mmsi = s.mmsi
            UNION SELECT n.event_id FROM numbers n JOIN vessel_identities i ON i.imo = n.imo
                  JOIN {_LISTINGS} l ON l.mmsi = i.mmsi
        )
        SELECT event_id, array_agg(mmsi) AS mmsis, max(end_time) AS end_time FROM ships
        WHERE event_id NOT IN (SELECT event_id FROM listed)
        GROUP BY event_id
        """, "event_id"),
    ),
    DataCheck(
        "sanctions_listing_without_flag", HOURLY, WARNING,
        "The IMO number of a ship in a ship-to-ship event is on the US or UK sanctions list, but the "
        "event is not marked.",
        _of_shown_sts_events(f"""
        SELECT s.event_id, s.mmsi, v.name, v.imo, l.listed_by, l.name AS listed_name, s.end_time
        FROM ({_RECENT_STS_SHIPS} AND e.sanctioned_vessel IS FALSE) s
        JOIN vessels v ON v.mmsi = s.mmsi
        JOIN {_LISTINGS} l ON l.imo = v.imo AND (l.listed_since IS NULL OR l.listed_since <= s.end_time)
        """, "event_id"),
    ),
    DataCheck(
        "deadweight_without_source", HOURLY, WARNING,
        "A ship's deadweight is shown as a known figure, but its source is not one we use, or the figure is missing.",
        """
        SELECT mmsi, name, dwt, dwt_source FROM vessels
        WHERE dwt_source IS NOT NULL
          AND (dwt IS NULL OR dwt <= 0
               OR dwt_source NOT IN ('registry', 'us_fleet_list', 'hormuz_now', 'gross_tonnage', 'sister_ships'))
        """,
    ),
    DataCheck(
        "deadweight_does_not_fit_hull", HOURLY, WARNING,
        f"The deadweight shown for a ship seen in the last 30 days is more than {MAX_HULL_MISMATCH} times larger or "
        "smaller than a hull of its size can carry. Usually it belongs to another ship with the same name. A length "
        "that is far too long or short for the beam is an AIS error, so then the beam is not used.",
        f"""
        SELECT mmsi, name, length, beam, dwt, dwt_source, round(({_HULL_DWT})::numeric, -2) AS hull_can_carry
        FROM vessels
        WHERE dwt_source IS NOT NULL AND dwt > 0 AND length > 0 AND last_seen > now() - interval '30 days'
          AND {_HULL_LENGTH} BETWEEN 60 AND {_LONGEST_TANKER_M}
          AND GREATEST(dwt, {_JUDGED_HULL_DWT}) / LEAST(dwt, {_JUDGED_HULL_DWT}) > {MAX_HULL_MISMATCH}
        """,
    ),
    DataCheck(
        "other_ships_shown_as_tankers", HOURLY, WARNING,
        "A ship on the map does not look like a tanker: it has another ship type, is longer than any tanker ever "
        "built (often a cruise or container ship), or its MMSI is not a ship's number.",
        f"""
        SELECT mmsi, name, ship_type, length, beam, last_seen, last_source FROM vessels
        WHERE last_seen > now() - interval '7 days' AND {_SHOWN}
          AND (ship_type IS NULL OR ship_type NOT BETWEEN 80 AND 89 OR length > {_LONGEST_TANKER_M}
               OR NOT (mmsi BETWEEN 200000000 AND 799999999
                       OR mmsi BETWEEN {SYNTHETIC_MMSI_BASE} AND {SYNTHETIC_MMSI_BASE + 9_999_999}))
        """,
    ),
    DataCheck(
        "fishing_boats_shown_as_tankers", NIGHTLY, WARNING,
        "A ship on the map said 'engaged in fishing' while moving at the speed of a fishing boat, in most of its "
        "reports on the way in the last day, so it is no tanker.",
        f"""
        SELECT vessels.mmsi, vessels.name, vessels.ship_type, vessels.length, p.fishing, p.reports
        FROM (
            SELECT mmsi, count(*) FILTER (WHERE nav_status = 7 AND speed <= {_FASTEST_FISHING_KN}) AS fishing,
                   count(*) AS reports
            FROM vessel_positions WHERE time > now() - interval '1 day' AND time <= now() AND speed > 1
            GROUP BY mmsi
        ) p JOIN vessels ON vessels.mmsi = p.mmsi
        WHERE p.fishing >= 5 AND p.fishing * 2 > p.reports AND {_SHOWN}
        """,
    ),
    DataCheck(
        "pipeline_brings_nothing_new", HOURLY, WARNING,
        "A data source has stored nothing new for longer than it should, even if its job says it ran well.",
        "SELECT * FROM (" + " UNION ALL ".join(
            f"SELECT '{what}' AS source, ({newest})::timestamptz AS newest, '{allowed}' AS allowed_age"
            for what, newest, allowed in _PIPELINES
        ) + ") sources WHERE newest IS NULL OR newest < now() - allowed_age::interval",
    ),
    DataCheck(
        "river_barges_shown", NIGHTLY, WARNING,
        f"More than {_MAX_SHIPS_FAR_INLAND} ships on the map lie on the Rhine above Duisburg or on the upper Danube, where "
        f"sea-going tankers do not come, or more than {_MAX_RIVER_CALLSIGNS} have the call sign of a river barge and no "
        "IMO number. So river barges are shown and counted as tankers again.",
        f"""
        WITH shown AS (
            SELECT mmsi, name, imo, callsign, length, beam, last_lat, last_lon,
                   COALESCE((last_lat BETWEEN 47.4 AND 51.3 AND last_lon BETWEEN 6.3 AND 9)
                            OR (last_lat BETWEEN 47.4 AND 49 AND last_lon BETWEEN 12.5 AND 19.2), false) AS far_inland,
                   COALESCE(trim(callsign) ~ '{RIVER_CALLSIGN}', false) AND NOT {_valid_imo("imo")}
                       AND mmsi / 1000000 IN ({", ".join(map(str, RIVER_MIDS))}) AS river_callsign
            FROM vessels WHERE last_seen > now() - interval '7 days' AND {_SHOWN}
        )
        SELECT * FROM shown
        WHERE (far_inland AND (SELECT count(*) FROM shown WHERE far_inland) > {_MAX_SHIPS_FAR_INLAND})
           OR (river_callsign AND (SELECT count(*) FROM shown WHERE river_callsign) > {_MAX_RIVER_CALLSIGNS})
        """,
    ),
    # At night on purpose: right after its first deploy the scan has thousands of old recordings to check, which
    # takes up to about 14 hours. That can fail one night, but not two in a row, so it opens no issue.
    DataCheck(
        "sts_recordings_not_joined", NIGHTLY, WARNING,
        "A ship-to-ship recording ended over 6 hours ago, but nobody checked if it continues an earlier meeting of "
        "the same two ships. The STS scan does that every 10 minutes, so it stopped working. Until it works again, "
        "one long meeting can be listed and counted as several.",
        """
        SELECT e.id, e.vessel_a_mmsi, e.vessel_b_mmsi, e.start_time, e.end_time FROM sts_events e
        WHERE e.end_time < now() - interval '6 hours' AND e.status <> 'dismissed'
          AND e.meeting_id IS NULL
        ORDER BY e.start_time
        """,
    ),
    DataCheck(
        "fleet_or_oil_sudden_jump", NIGHTLY, WARNING,
        "The number of ships counted, or the oil on water, was more than 20% away from the days before. The real "
        "fleet does not change that fast, so look for a new or lost data source, or ships counted twice.",
        """
        WITH days AS (
            SELECT time::date AS day, percentile_cont(0.5) WITHIN GROUP (ORDER BY ships_counted) AS ships,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY total_bbl) AS oil_bbl
            FROM oil_on_water_snapshots
            WHERE time >= current_date - 8 AND time < current_date
            GROUP BY 1
        ), before AS (
            SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY ships) AS ships,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY oil_bbl) AS oil_bbl
            FROM days WHERE day < current_date - 1 HAVING count(*) >= 3
        )
        SELECT days.day, m.what, m.value, m.usual FROM days, before,
            LATERAL (VALUES ('ships counted', days.ships, before.ships),
                            ('oil on water (barrels)', days.oil_bbl, before.oil_bbl)) AS m(what, value, usual)
        WHERE days.day = current_date - 1 AND abs(m.value - m.usual) > 0.2 * m.usual
        """,
    ),
    DataCheck(
        "rows_without_their_ship", NIGHTLY, WARNING,
        "A row belongs to a ship that is not in the database, or an STS event says its oil came from a third ship.",
        " UNION ALL ".join(
            f"SELECT '{table}.{column}' AS place, t.{column} AS mmsi, count(*) AS rows FROM {table} t "
            f"WHERE NOT EXISTS (SELECT 1 FROM vessels v WHERE v.mmsi = t.{column}) GROUP BY t.{column}"
            for table, column in _SHIP_REFERENCES
        ) + """
        UNION ALL
        SELECT 'vessel_positions.mmsi', p.mmsi, count(*) FROM vessel_positions p
        WHERE p.time > now() - interval '1 day' AND p.time <= now()
          AND NOT EXISTS (SELECT 1 FROM vessels v WHERE v.mmsi = p.mmsi)
        GROUP BY p.mmsi
        UNION ALL
        SELECT 'sts_events.cargo_from_mmsi', cargo_from_mmsi, count(*) FROM sts_events
        WHERE cargo_from_mmsi NOT IN (vessel_a_mmsi, vessel_b_mmsi) GROUP BY cargo_from_mmsi
        """,
    ),
    DataCheck(
        "prices_on_a_closed_day", HOURLY, WARNING,
        "A daily price is stored on a Saturday or Sunday, when the market is closed, so daily changes are wrong.",
        """
        SELECT 'oil_prices' AS daily_table, price_date AS day, NULL AS symbol
        FROM oil_prices WHERE extract(isodow FROM price_date) > 5
        UNION ALL SELECT 'oil_macro_daily', date, NULL FROM oil_macro_daily WHERE extract(isodow FROM date) > 5
        -- Exchange rates stored before 27 December 2026 have Monday on Sunday in summer
        UNION ALL SELECT 'market_bars_daily', bar_date, symbol FROM market_bars_daily
        WHERE extract(isodow FROM bar_date) > 5 AND (symbol NOT LIKE '%=X' OR bar_date > '2026-12-27')
        """,
    ),
    DataCheck(
        "missing_days", NIGHTLY, WARNING,
        "A daily table has no rows for a day of the last 30, so charts and forecasts have a hole there.",
        " UNION ALL ".join(
            f"""
            SELECT '{table}' AS daily_table, day::date AS missing_day
            FROM (SELECT GREATEST(min({day}), current_date - 30) AS first_day FROM {table}) t,
                 generate_series(t.first_day, {last_day}, interval '1 day') AS day
            WHERE day::date NOT IN (SELECT {day} FROM {table} WHERE {day} >= current_date - 30)
            """
            for table, day, last_day in _DAILY_TABLES
        ),
    ),
    DataCheck(
        "ports_without_destination_code", HOURLY, WARNING,
        "A port is linked to no destination code, so the number of ships on their way to it is unknown. Add its code "
        "in app/services/port_code_links.py.",
        f"""
        SELECT p.id, p.name FROM ports p
        WHERE EXISTS (SELECT 1 FROM unlocode_ports)
          AND NOT EXISTS (SELECT 1 FROM unlocode_ports u WHERE u.oil_port_id = p.id)
          AND p.name NOT IN ({", ".join(f"'{name}'" for name in PORTS_WITHOUT_A_CODE)})
        """,
    ),
)
