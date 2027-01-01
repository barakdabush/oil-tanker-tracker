"""One case per data check: rows that must pass, and rows that must be found next to them.

``test_every_check_has_a_case`` (in CI) fails when a check has no case here; the cases themselves need a
database and run in test_checks_on_postgres.py. SQL is used so that a case reads like the stored data.
"""

from dataclasses import dataclass
from typing import Optional

from app.services.data_checks.checks import (
    _DAILY_TABLES,
    _MAX_RIVER_CALLSIGNS,
    _MAX_SHIPS_FAR_INLAND,
    _MAX_SHIPS_JUMPING,
)


@dataclass(frozen=True)
class Case:
    good: tuple[str, ...]
    bad: tuple[str, ...]
    found: int  # how many rows the check returns for ``bad``


def ship(mmsi: int, **columns) -> str:
    """A ship seen now. Values are SQL."""
    columns = {"name": f"'SHIP {mmsi}'", "ship_type": 80, "length": 250, "beam": 44, "last_seen": "now()"} | columns
    return f"INSERT INTO vessels (mmsi, {', '.join(columns)}) VALUES ({mmsi}, {', '.join(map(str, columns.values()))})"


def position(mmsi: int, minutes_ago: float = 15, lat="25.0", lon="55.0", speed="12", nav_status="0") -> str:
    """The default time is inside the window that the first run of a check of new rows reads."""
    return (
        "INSERT INTO vessel_positions (time, mmsi, latitude, longitude, speed, nav_status) VALUES "
        f"(now() - interval '1 minute' * {minutes_ago}, {mmsi}, {lat}, {lon}, {speed}, {nav_status})"
    )


def sts(a: int, b: int, hours_ago: float = 10, hours: float = 2, **columns) -> str:
    """An event far from any port, unless ``lat`` and ``lon`` are given."""
    start = f"now() - interval '1 hour' * {hours_ago}"
    columns = {
        "id": "gen_random_uuid()", "vessel_a_mmsi": a, "vessel_b_mmsi": b, "status": "'detected'", "lat": 10, "lon": -30,
        "start_time": start, "end_time": f"{start} + interval '1 hour' * {hours}",
    } | columns
    return f"INSERT INTO sts_events ({', '.join(columns)}) VALUES ({', '.join(map(str, columns.values()))})"


def listing(uid: int, imo="NULL", mmsi="NULL") -> str:
    return f"INSERT INTO ofac_sanctioned_vessels (uid, name, imo, mmsi) VALUES ({uid}, 'LISTED {uid}', {imo}, {mmsi})"


def uk_listing(uid: str, imo, designated_on="'2025-05-09'") -> str:
    return (
        "INSERT INTO uk_sanctioned_vessels (uid, imo, name, regime, designated_on) "
        f"VALUES ('{uid}', {imo}, 'LISTED {uid}', 'The Russia (Sanctions) (EU Exit) Regulations 2019', {designated_on})"
    )


def snapshot(days_ago: int, ships: int = 5000, bbl: float = 1.0e9) -> str:
    return (
        "INSERT INTO oil_on_water_snapshots (time, total_bbl, low_bbl, high_bbl, ships_counted, ships_live, "
        "ships_carried, ships_expired, untracked_extrapolated_bbl, detail) VALUES "
        f"((now() AT TIME ZONE 'UTC')::date - {days_ago} + time '12:00' AT TIME ZONE 'UTC', "
        f"{bbl}, 1, 1, {ships}, 1, 1, 1, 0, '{{}}')"
    )


SHIPS = (ship(211000001), ship(211000002), ship(211000003))
UUID_1, UUID_2 = "'00000000-0000-0000-0000-000000000001'", "'00000000-0000-0000-0000-000000000002'"

_PORT = "INSERT INTO ports (id, name, latitude, longitude) VALUES (1, 'Port', 1, 1)"
_DAY = "(now() AT TIME ZONE 'UTC')::date"

def _cargo(mmsi: int, arrived_h: int, left_h: int) -> str:
    return (
        "INSERT INTO cargo_events (id, mmsi, port_id, event_type, arrival_time, departure_time) VALUES "
        f"(gen_random_uuid(), {mmsi}, 1, 'loading', now() - interval '{arrived_h} hours', now() - interval '{left_h} hours')"
    )


_HOUR = "date_trunc('hour', now())"  # One time for every row of a case, so a call and its event can match


def _event(key: int, mmsi: int, arrived_h: float, departed_h: float, before="8.6", after="13.8", kind="loading", barrels=700000) -> str:
    """A cargo event with a fixed id (``key``), so that a port call can point at it."""
    return (
        "INSERT INTO cargo_events (id, mmsi, port_id, event_type, arrival_time, departure_time, draft_arrival, "
        "draft_departure, estimated_volume_barrels, created_at) VALUES "
        f"('00000000-0000-0000-0000-{key:012d}', {mmsi}, 1, '{kind}', {_HOUR} - interval '{arrived_h} hours', "
        f"{_HOUR} - interval '{departed_h} hours', {before}, {after}, {barrels}, {_HOUR} - interval '{departed_h} hours')"
    )


def _call(mmsi: int, arrived_h: float, departed_h: float, event: Optional[int] = None) -> str:
    """A port call stored 20 days ago, at the times of its event when it has one."""
    link = "NULL" if event is None else f"'00000000-0000-0000-0000-{event:012d}'"
    return (
        "INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, outcome, cargo_event_id, "
        f"created_at) VALUES (gen_random_uuid(), {mmsi}, 1, {_HOUR} - interval '{arrived_h} hours', "
        f"{_HOUR} - interval '{arrived_h} hours', {_HOUR} - interval '{departed_h} hours', 'loading', {link}, "
        "now() - interval '20 days')"
    )


def _snapshot(days_ago: int, events: int, barrels: int) -> str:
    return (
        "INSERT INTO oil_market_snapshots (snapshot_date, cargo_events_24h, estimated_volume_barrels_24h) "
        f"VALUES (current_date - {days_ago}, {events}, {barrels})"
    )


def _event_on_day(key: int, days_ago: int, barrels: int = 700000) -> str:
    """A cargo event counted on a day ``days_ago``, at noon UTC."""
    return (
        "INSERT INTO cargo_events (id, mmsi, port_id, event_type, departure_time, estimated_volume_barrels, created_at) "
        f"VALUES ('00000000-0000-0000-0000-{key:012d}', 211000001, 1, 'loading', "
        f"(current_date - {days_ago})::timestamp AT TIME ZONE 'UTC' + interval '12 hours', {barrels}, "
        f"(current_date - {days_ago})::timestamp AT TIME ZONE 'UTC' + interval '12 hours')"
    )


# Every source fresh. ``ago`` is a day old for dates, and an hour for times
_FRESH_SOURCES = (
    *SHIPS[:1],
    _PORT,
    f"""INSERT INTO oil_fundamentals_weekly (report_date, eia_crude_stocks_kbbl, eia_cushing_stocks_kbbl,
        eia_spr_stocks_kbbl, eia_refinery_util_pct, eia_crude_exports_kbd, cftc_mm_net) VALUES ({_DAY} - 12, 1, 1, 1, 1, 1, 1)""",
    f"INSERT INTO oil_prices (price_date, brent_close_usd, wti_close_usd) VALUES ({_DAY} - 4, 70, 66)",
    f"INSERT INTO oil_macro_daily (date, dxy_close) VALUES ({_DAY} - 4, 100)",
    f"INSERT INTO market_bars_daily (symbol, bar_date, close) VALUES ('BZ=F', {_DAY} - 4, 70)",
    f"INSERT INTO strait_risk_daily (date, hormuz_crisis_pressure) VALUES ({_DAY} - 1, 50)",
    f"INSERT INTO portwatch_chokepoint_daily (portid, date, portname, n_total, n_tanker, n_cargo, n_container) "
    f"VALUES ('chokepoint1', {_DAY} - 12, 'Suez', 1, 1, 0, 0)",
    "INSERT INTO chokepoints (id, name) VALUES (1, 'Strait')",
    "INSERT INTO chokepoint_passages (chokepoint_id, mmsi, passed_at, inward, silence_hours, cargo_status) "
    "VALUES (1, 211000001, now() - interval '1 hour', true, 1, 'unknown')",
    f"INSERT INTO portwatch_port_daily (portid, date, portname, portcalls_tanker, import_tanker_t, export_tanker_t) "
    f"VALUES ('port1', {_DAY} - 12, 'Port', 1, 1, 1)",
    "INSERT INTO news_articles (url_hash, url, source, source_tier, title, published_at) VALUES ('h', 'u', 's', 1, 't', now())",
    snapshot(0).replace(f"{_DAY} - 0 + time '12:00' AT TIME ZONE 'UTC'", "now() - interval '1 hour'"),
    "INSERT INTO oil_flow_estimates (time, well_observed_ships, observed_loads_bbl_d, detail) VALUES (now(), 1, 1, '{}')",
    f"INSERT INTO data_coverage_daily (stat_date, status, positions_count, distinct_vessels, active_hours, port_stats_ports) "
    f"VALUES ({_DAY}, 'ok', 1, 1, 1, 1)",
    f"INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count) VALUES (1, {_DAY}, 1, 1)",
    f"INSERT INTO port_inbound_daily (port_id, stat_date, inbound_count, updated_at) VALUES (1, {_DAY}, 1, now())",
    "INSERT INTO ais_coverage_cells (cell_lat, cell_lon, active_hours, window_hours, vessels, covered, updated_at) "
    "VALUES (1, 1, 1, 1, 1, true, now())",
    "INSERT INTO vessel_schedules (mmsi, schedule_status, evaluated_at) VALUES (211000001, 'unmapped', now())",
    "INSERT INTO ais_gaps (id, mmsi, gap_start, status) VALUES (gen_random_uuid(), 211000001, now(), 'monitoring')",
    "INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, outcome) "
    "VALUES (gen_random_uuid(), 211000001, 1, now(), now(), now(), 'no_draft')",
    "INSERT INTO cargo_events (id, mmsi, event_type) VALUES (gen_random_uuid(), 211000001, 'loading')",
    sts(211000001, 211000001),
)

# The daily tables, filled for the last 10 days; older days are before the first row, so not missing
_DAYS = f"generate_series({_DAY} - 10, {_DAY}, interval '1 day') AS d"
_FULL_DAILY_TABLES = (
    _PORT,
    f"INSERT INTO oil_market_snapshots (snapshot_date) SELECT d::date FROM {_DAYS}",
    f"INSERT INTO data_coverage_daily (stat_date, status, positions_count, distinct_vessels, active_hours, port_stats_ports) "
    f"SELECT d::date, 'ok', 1, 1, 1, 1 FROM {_DAYS}",
    f"INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count) SELECT 1, d::date, 1, 1 FROM {_DAYS}",
    f"INSERT INTO port_inbound_daily (port_id, stat_date, inbound_count, updated_at) SELECT 1, d::date, 1, now() FROM {_DAYS}",
    f"INSERT INTO port_presence_daily (port_id, stat_date, data_source) SELECT 1, d::date, 'unknown' FROM {_DAYS}",
    f"INSERT INTO strait_risk_daily (date) SELECT d::date FROM {_DAYS}",
    f"INSERT INTO fleet_movement_daily (day, shown_ships_rule, calculation) SELECT d::date, 1, 1 FROM {_DAYS}",
    *(snapshot(days_ago) for days_ago in range(11)),
    f"INSERT INTO portwatch_chokepoint_daily (portid, date, portname, n_total, n_tanker, n_cargo, n_container) "
    f"SELECT 'chokepoint1', d::date, 'Suez', 1, 1, 0, 0 FROM {_DAYS} WHERE d < {_DAY} - 5",
    f"INSERT INTO portwatch_port_daily (portid, date, portname, portcalls_tanker, import_tanker_t, export_tanker_t) "
    f"SELECT 'port1', d::date, 'Port', 1, 1, 1 FROM {_DAYS} WHERE d < {_DAY} - 5",
)

_JUMPING = range(212000001, 212000002 + _MAX_SHIPS_JUMPING)


def _jump(mmsi: int) -> tuple[str, str]:
    return position(mmsi, minutes_ago=75), position(mmsi, minutes_ago=15, lat="26.5")  # 167 km in an hour


CASES: dict[str, Case] = {
    "positions_impossible_place": Case(
        good=(
            *SHIPS, position(211000001, lat="-90", lon="180"), position(211000002, lat="0", lon="9"),
            position(211000003, minutes_ago=300, lat="95"),  # Older than the window
        ),
        bad=(
            position(211000001, 16, lat="91"), position(211000001, 17, lon="-181"), position(211000001, 18, lat="0", lon="0"),
            position(211000001, 19, lat="'NaN'"),
        ),
        found=4,
    ),
    "positions_in_the_future": Case(
        good=(*SHIPS, position(211000001), position(211000002, minutes_ago=-5)),  # Clocks differ a little
        bad=(position(211000003, minutes_ago=-60),),
        found=1,
    ),
    "positions_impossible_speed": Case(
        good=(*SHIPS, position(211000001, speed="0"), position(211000002, speed="24.9"), position(211000003, speed="NULL")),
        bad=(position(211000001, 16, speed="102.3"), position(211000001, 17, speed="-1")),
        found=2,
    ),
    "positions_impossible_jump": Case(
        good=(
            *(ship(mmsi) for mmsi in _JUMPING),
            *_jump(_JUMPING[0]),  # One alone is normal
            position(_JUMPING[1], minutes_ago=75, lon="179.9"), position(_JUMPING[1], lon="-179.9"),  # Over the date line
        ),
        bad=("DELETE FROM vessel_positions", *(sql for mmsi in _JUMPING for sql in _jump(mmsi))),
        found=len(_JUMPING),
    ),
    "ship_counted_twice": Case(
        good=(
            ship(211000001, imo=9308065), ship(211000002, imo=9308065, superseded_by_mmsi=211000001),
            ship(211000003, imo=9280885), ship(211000004, imo=9280885, last_seen="now() - interval '20 days'"),
            ship(211000005, imo=1310720), ship(211000006, imo=1310720),  # No IMO number, seen live
        ),
        bad=(ship(211000007, imo=9308065),),
        found=1,
    ),
    "replaced_record_points_wrong": Case(
        good=(ship(211000001), ship(211000002, superseded_by_mmsi=211000001)),
        bad=(
            ship(211000003, superseded_by_mmsi=211000002),  # A chain
            ship(211000004, superseded_by_mmsi=211000004),  # Itself
            ship(211000005, superseded_by_mmsi=211000006), ship(211000006, superseded_by_mmsi=211000005),  # A loop
            ship(211000007, superseded_by_mmsi=211999999),  # Unknown
        ),
        found=5,
    ),
    "sts_same_pair_twice": Case(
        good=(
            *SHIPS,
            sts(211000001, 211000002, 30), sts(211000002, 211000001, 20),  # Met again after sailing apart
            sts(211000001, 211000003, 30),
            sts(211000002, 211000003, 30, id=UUID_1, meeting_id=UUID_1),
            sts(211000003, 211000002, 29, meeting_id=UUID_1),  # Two recordings of one meeting
            sts(211000001, 211000002, 30, status="'dismissed'"),
        ),
        bad=(
            sts(211000002, 211000001, 29),
            ship(211000004, superseded_by_mmsi=211000003, superseded_surely="true"), sts(211000004, 211000001, 29),
        ),
        found=2,
    ),
    "river_barges_shown": Case(
        good=(
            *(ship(244000000 + i, length=110, beam=12, last_lat=50, last_lon=8) for i in range(20)),  # Hidden by the rule
            ship(205378590, length=511, beam=63, last_lat=50.29, last_lon=7.61),  # One with a wrong size, seen live
            *(ship(211000000 + i, last_lat=51.9, last_lon=4.2) for i in range(20)),  # Rotterdam
            # The largest barges, with our estimate of their weight: hidden by the rule
            *(ship(205000000 + i, length=135, beam=14, dwt=9000, callsign="'OT5302'") for i in range(_MAX_RIVER_CALLSIGNS + 1)),
            # The same kind of call sign: with an IMO number, from Japan, and a few with a known weight
            *(ship(245000000 + i, callsign="'PB4966'", imo=9308065) for i in range(_MAX_RIVER_CALLSIGNS + 1)),
            *(ship(431000000 + i, callsign="'JD2345'") for i in range(_MAX_RIVER_CALLSIGNS + 1)),
            *(ship(246000000 + i, dwt=9000, dwt_source="'registry'", callsign="'PH6149'") for i in range(_MAX_RIVER_CALLSIGNS)),
        ),
        # As if the rule stopped working: another width
        bad=tuple(ship(269000000 + i, length=110, beam=25, last_lat=48.2, last_lon=16.4) for i in range(_MAX_SHIPS_FAR_INLAND)),
        found=_MAX_SHIPS_FAR_INLAND + 1,
    ),
    "sts_recordings_not_joined": Case(
        good=(
            *SHIPS,
            sts(211000001, 211000002, 60, id=UUID_1, meeting_id=UUID_1), sts(211000001, 211000002, 40, meeting_id=UUID_1),
            sts(211000001, 211000003, hours_ago=5),  # Just ended
            sts(211000001, 211000003, 40, end_time="NULL"),  # Still going on
            sts(211000001, 211000003, 40, status="'dismissed'"),
        ),
        # Two recordings of one meeting, hours apart
        bad=(sts(211000002, 211000003, 40), sts(211000003, 211000002, 30)),
        found=2,
    ),
    "sts_ship_with_itself": Case(
        good=(
            ship(211000001, imo=9308065), ship(211000002, imo=9280885), ship(211000003), ship(211000004),
            ship(211000005, superseded_by_mmsi=211000003, superseded_surely="false"),
            sts(211000001, 211000002), sts(211000003, 211000004), sts(211000003, 211000005),
        ),
        bad=(
            sts(211000001, 211000001),
            ship(211000006, imo=9308065), sts(211000001, 211000006),
            ship(211000007, superseded_by_mmsi=211000003, superseded_surely="true"), sts(211000003, 211000007),
        ),
        found=3,
    ),
    "sts_draft_counted_twice": Case(
        good=(
            *SHIPS,
            sts(211000001, 211000002, 40, id=UUID_1, meeting_id=UUID_1, draft_basis="'own'",
                vessel_a_draft_change="-3.4", estimated_volume_barrels=200000),
            # The next recording of the same meeting keeps the draft but has no barrels
            sts(211000001, 211000002, 30, meeting_id=UUID_1, vessel_a_draft_change="-3.4"),
            # Another meeting, split fairly, and a different change
            sts(211000001, 211000003, 20, id=UUID_2, meeting_id=UUID_2, draft_basis="'split'",
                vessel_a_draft_change="-3.4", estimated_volume_barrels=100000),
            sts(211000001, 211000003, 20, draft_basis="'own'", vessel_a_draft_change="-5", estimated_volume_barrels=1000),
            sts(211000001, 211000003, 20, draft_basis="'shared'", vessel_a_draft_change="-3.4"),
        ),
        bad=(
            sts(211000003, 211000001, 20, draft_basis="'own'", vessel_b_draft_change="-3.4", estimated_volume_barrels=200000),
            sts(211000002, 211000003, 20, draft_basis="'shared'", estimated_volume_barrels=5000),
        ),
        found=3,  # The shared one is listed once for each of its two ships
    ),
    "port_calls_overlap": Case(
        good=(
            *SHIPS, _PORT,
            _call(211000001, 100, 90), _call(211000001, 80, 70),  # One after the other
            _call(211000002, 95, 75),  # Another ship at the same time
        ),
        bad=(_call(211000003, 50, 40), _call(211000003, 45, 30)),
        found=1,
    ),
    "cargo_event_without_port_call": Case(
        good=(
            *SHIPS, _PORT,
            _event(1, 211000001, 30, 20), _call(211000001, 30, 20, event=1),
            _event(2, 211000002, 600, 590),  # From the old detector, before port calls were stored
        ),
        bad=(_event(3, 211000003, 12, 2),),
        found=1,
    ),
    "cargo_without_drafts": Case(
        good=(
            *SHIPS, _PORT,
            _event(1, 211000001, 30, 20), _call(211000001, 30, 20, event=1),
            _event(2, 211000002, 30, 20, before="14.0", after="9.0", kind="unloading"), _call(211000002, 30, 20, event=2),
            _event(3, 211000003, 61, 59, before="NULL"), _call(211000003, 60, 50, event=3),  # Old detector: its own times
        ),
        bad=(
            _event(4, 211000001, 90, 80, before="NULL"), _call(211000001, 90, 80, event=4),
            _event(5, 211000002, 90, 80, before="13.8", after="8.6"), _call(211000002, 90, 80, event=5),  # Rose, not sank
        ),
        found=2,
    ),
    "cargo_larger_than_hull": Case(
        good=(ship(211000001, dwt=100000), _PORT, _event(1, 211000001, 30, 20, barrels=700000)),
        bad=(_event(2, 211000001, 90, 80, barrels=900000),),
        found=1,
    ),
    "stored_days_cargo_not_recounted": Case(
        good=(
            *SHIPS, _PORT,
            _event_on_day(1, 10),  # The first event: days before it are not judged
            _event_on_day(2, 3), _snapshot(3, 1, 700000),
            _snapshot(5, 0, 0),
        ),
        bad=(_event_on_day(3, 5, 500000),),  # Recorded late: its day still says 0
        found=1,
    ),
    "port_cargo_counted_twice": Case(
        good=(
            *SHIPS, _PORT,
            _cargo(211000001, 100, 80),
            _cargo(211000001, 40, 20),  # A shuttle: the same ship again, after the first visit
            _cargo(211000002, 100, 80),
        ),
        bad=(_cargo(211000003, 100, 40), _cargo(211000003, 60, 40)),
        found=1,
    ),
    "sanctions_flag_without_listing": Case(
        good=(
            ship(211000001, imo=9308065), ship(211000002), ship(211000003), ship(211000004), ship(211000005),
            listing(1, imo=9308065), listing(2, mmsi=211000003), listing(3, imo=9280885),
            # Sent a listed IMO earlier
            "INSERT INTO vessel_identities VALUES (211000004, 9280885, '', 'ais', now(), now())",
            sts(211000001, 211000002, sanctioned_vessel="true"), sts(211000002, 211000003, sanctioned_vessel="true"),
            sts(211000004, 211000002, sanctioned_vessel="true"), sts(211000005, 211000002, sanctioned_vessel="false"),
            sts(211000005, 211000002, hours_ago=100, sanctioned_vessel="true"),  # The list may have changed since
            ship(211000006, imo=9413559), uk_listing("RUS2351", 9413559), sts(211000006, 211000002, sanctioned_vessel="true"),
        ),
        bad=(sts(211000005, 211000002, sanctioned_vessel="true"),),
        found=1,
    ),
    "sanctions_listing_without_flag": Case(
        good=(
            ship(211000001, imo=9308065), ship(211000002), listing(1, imo=9308065),
            sts(211000001, 211000002, sanctioned_vessel="true"),
            sts(211000001, 211000002, sanctioned_vessel="NULL"),  # Not looked at yet
            ship(211000003, imo=9413559), uk_listing("RUS2351", 9413559),
            ship(211000004, imo=9562233), uk_listing("RUS9999", 9562233, designated_on="now()::date + 1"),
            sts(211000004, 211000002, sanctioned_vessel="false"),  # Put on the list after the meeting
        ),
        bad=(sts(211000002, 211000001, sanctioned_vessel="false"), sts(211000002, 211000003, sanctioned_vessel="false")),
        found=2,
    ),
    "deadweight_without_source": Case(
        good=(ship(211000001, dwt=105000, dwt_source="'registry'"), ship(211000002, dwt=105000), ship(211000003)),
        bad=(ship(211000004, dwt=105000, dwt_source="'guess'"), ship(211000005, dwt_source="'registry'")),
        found=2,
    ),
    "deadweight_does_not_fit_hull": Case(
        good=(
            ship(211000001, dwt=105000, dwt_source="'registry'"),
            ship(211000002, length=44, beam=250, dwt=105000, dwt_source="'registry'"),  # Swapped
            ship(211000003, length=250, beam=1, dwt=105000, dwt_source="'registry'"),  # Unusable beam
            ship(211000004, length=85, beam=11, dwt=162090),  # Our own guess is never shown
            ship(211000005, length=330, beam=60, dwt=300000, dwt_source="'registry'"),
            ship(211000006, length=64, beam="NULL", dwt=915, dwt_source="'hormuz_now'"),
            ship(211000007, length=68, beam=30, dwt=1266, dwt_source="'hormuz_now'"),  # The beam is a typing error
        ),
        # Seen live on 2026-12-25: a barge with the deadweight of a Suezmax of the same name
        bad=(ship(244719111, length=85, beam=11, dwt=162090, dwt_source="'hormuz_now'"),),
        found=1,
    ),
    "other_ships_shown_as_tankers": Case(
        good=(
            ship(211000001), ship(990000123), ship(211000002, length="NULL", beam="NULL"),
            ship(211000003, ship_type="NULL", length=20, beam=5),  # Too small to be shown
            ship(211000004, length=512, last_seen="now() - interval '20 days'"),
        ),
        bad=(
            ship(247435300, length=534, beam=27),  # A cruise ship, seen live on 2026-12-25
            ship(211000005, ship_type=30), ship(211000006, ship_type="NULL"), ship(8567423),
        ),
        found=4,
    ),
    "fishing_boats_shown_as_tankers": Case(
        good=(*SHIPS, *(position(211000001, 15 + i, nav_status=7 if i < 4 else 0) for i in range(12)),
              *(position(211000002, 15 + i, nav_status="NULL") for i in range(12)),
              # Seen live on 2026-12-26: a tank barge with a wrong status, in harbour and then sailing
              ship(205505590, length=110, beam=12), *(position(205505590, 15 + i, speed="0", nav_status=7) for i in range(20)),
              *(position(205505590, 40 + i, speed="8.2", nav_status=7) for i in range(8))),
        bad=tuple(position(211000003, 15 + i, speed="3.5", nav_status=7) for i in range(6)),
        found=1,
    ),
    "pipeline_brings_nothing_new": Case(
        good=_FRESH_SOURCES,
        bad=(
            # The EIA bug: rows keep coming, without the stocks
            "UPDATE oil_fundamentals_weekly SET eia_crude_stocks_kbbl = NULL",
            "UPDATE oil_on_water_snapshots SET time = now() - interval '5 hours'",
        ),
        found=2,
    ),
    "fleet_or_oil_sudden_jump": Case(
        good=(*(snapshot(d, 5000 + 50 * d, 1.0e9 + 2.0e7 * d) for d in range(1, 8)), snapshot(0, ships=10)),
        bad=("DELETE FROM oil_on_water_snapshots WHERE time::date = (now() AT TIME ZONE 'UTC')::date - 1",
             snapshot(1, ships=7000, bbl=1.5e9)),
        found=2,
    ),
    "rows_without_their_ship": Case(
        good=(*SHIPS, position(211000001), sts(211000001, 211000002, cargo_from_mmsi=211000002), sts(211000001, 211000002)),
        bad=(
            "SET session_replication_role = replica",  # Foreign keys refuse such rows; a restore or a repair may not
            position(211999999),
            "INSERT INTO ais_gaps (id, mmsi, gap_start, status) VALUES (gen_random_uuid(), 211999999, now(), 'dark')",
            "SET session_replication_role = DEFAULT",
            sts(211000001, 211000002, cargo_from_mmsi=211000003),
        ),
        found=3,
    ),
    "prices_on_a_closed_day": Case(
        good=(
            "INSERT INTO oil_prices (price_date, brent_close_usd) VALUES ('2026-12-18', 90), ('2026-12-21', 91)",
            "INSERT INTO oil_macro_daily (date, vix_close) VALUES ('2026-12-18', 15)",
            "INSERT INTO market_bars_daily (symbol, bar_date, close) VALUES ('BZ=F', '2026-12-18', 90), "
            "('CAD=X', '2026-07-05', 1.4)",
        ),
        bad=(
            "INSERT INTO oil_prices (price_date, brent_close_usd) VALUES ('2026-12-20', 88)",
            "INSERT INTO oil_macro_daily (date, natgas_close) VALUES ('2026-12-20', 3)",
            "INSERT INTO market_bars_daily (symbol, bar_date, close) VALUES ('BZ=F', '2026-12-20', 88), "
            "('CAD=X', '2027-01-03', 1.4)",
        ),
        found=4,
    ),
    "missing_days": Case(
        good=_FULL_DAILY_TABLES,
        bad=tuple(f"DELETE FROM {table} WHERE {day} = {_DAY} - 7" for table, day, _ in _DAILY_TABLES),
        found=len(_DAILY_TABLES),
    ),
    "ports_without_destination_code": Case(
        good=(
            _PORT, "INSERT INTO ports (id, name, latitude, longitude) VALUES (12, 'Bonny', 4.4, 7.2)",  # Known: no code
            "INSERT INTO unlocode_ports (locode, name, normalized_name, country_code, region, latitude, longitude, "
            "is_anchorage, oil_port_id) VALUES ('XXAAA', 'Port', 'PORT', 'XX', 'x', 1, 1, false, 1)",
        ),
        bad=("INSERT INTO ports (id, name, latitude, longitude) VALUES (2, 'New port', 2, 2)",),
        found=1,
    ),
}
