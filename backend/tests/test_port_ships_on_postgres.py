"""Ships inside, waiting at and coming to a port, on a real PostgreSQL (TEST_DATABASE_URL; no PostGIS needed)."""

import os
from datetime import date, datetime, timedelta, timezone

import psycopg2
import psycopg2.extras
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.database import Base
from app.models import Vessel
from app.services.port_code_links import link_codes_to_ports
from app.services.port_overview import port_figures
from app.services.port_inbound import has_destination_code, record_inbound_counts, vessels_inbound
from app.api.ports import get_port_congestion, get_port_history, get_port_vessels, get_ports_summary, get_ports_trends, list_ports
from app.services import cargo_detector, port_presence, port_stay_tracker
from app.services.alert_measurements import measure_port_queues, measure_port_waits
from app.services.port_reception import silent_ports_before, silent_ports_now
from app.services.port_presence import missing_days, record_port_day
from app.services.port_stats_backfill import ZoneIndex
from app.services.port_stay_tracker import PortStayTracker
from app.services.port_wait_tracker import port_wait_index_hours
from app.types.alert_rules import Measurement
from app.types.port_presence import HISTORY, REPLAY, UNKNOWN
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE, SHOWN_SHIPS_RULE, commercial_tanker_filter
from tests.data_checks.barge_ships import ALL_COMBINATIONS, COLUMNS, is_shown

_SERVER = make_url(os.environ.get("TEST_DATABASE_URL", settings.DATABASE_URL_SYNC)).set(drivername="postgresql")
_URL = _SERVER.set(database="port_ships_test")
_TABLES = (
    "vessels", "vessel_positions", "vessel_state_history", "port_daily_stats", "port_presence_daily", "port_inbound_daily",
    "unlocode_ports", "vessel_schedules", "data_coverage_daily", "port_berthings", "cargo_events", "port_calls", "port_stays", "data_repairs",
)
DAY = datetime(2026, 12, 20, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
ROTTERDAM, SOHAR, BONNY = 25, 11, 12


def _connect(url):
    conn = psycopg2.connect(url.render_as_string(hide_password=False))
    conn.autocommit = True
    return conn


@pytest.fixture(scope="module")
def _database():
    try:
        admin = _connect(_SERVER)
    except psycopg2.OperationalError as e:
        pytest.skip(f"needs a PostgreSQL server (TEST_DATABASE_URL): {e}")
    with admin.cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS {_URL.database} WITH (FORCE)")
        cursor.execute(f"CREATE DATABASE {_URL.database}")
    admin.close()
    conn = _connect(_URL)
    # The model has PostGIS columns. They stay empty here, so stand-ins are enough to read a port without PostGIS
    conn.cursor().execute("""
        CREATE TABLE ports (
            id INT PRIMARY KEY, name TEXT, latitude FLOAT, longitude FLOAT, country TEXT, region TEXT, port_type TEXT,
            position BYTEA, berth_boundary BYTEA, anchorage_boundary BYTEA, max_vessel_size TEXT,
            oil_capacity_barrels FLOAT, max_parallel_berths INT, portwatch_portid TEXT
        );
        CREATE FUNCTION ST_AsBinary(BYTEA) RETURNS BYTEA LANGUAGE sql AS 'SELECT $1';
        CREATE FUNCTION ST_AsEWKB(BYTEA) RETURNS BYTEA LANGUAGE sql AS 'SELECT $1';
        CREATE FUNCTION ST_AsGeoJSON(BYTEA) RETURNS TEXT LANGUAGE sql AS 'SELECT NULL::text';
    """)
    engine = create_engine(_URL)
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in _TABLES])
    engine.dispose()
    yield conn
    conn.close()


@pytest.fixture
def db(_database):
    cursor = _database.cursor()
    cursor.execute(f"TRUNCATE ports, {', '.join(_TABLES)} CASCADE")
    cursor.execute(
        "INSERT INTO ports VALUES (25, 'Rotterdam', 51.9, 4.48), (11, 'Sohar', 24.367, 56.748), (12, 'Bonny', 4.4, 7.2)"
    )
    return cursor


@pytest.fixture
async def session(db):
    engine = create_async_engine(_URL.set(drivername="postgresql+asyncpg"), poolclass=NullPool)
    async with AsyncSession(engine, expire_on_commit=False) as opened:
        yield opened
    await engine.dispose()


def _ship(db, mmsi, *, state="in_transit_laden", speed=12.0, seen=NOW, newer_record=None, length=250, beam=44, dwt=None):
    db.execute(
        "INSERT INTO vessels (mmsi, length, beam, dwt, operational_state, last_speed, last_seen, superseded_by_mmsi) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", (mmsi, length, beam, dwt, state, speed, seen, newer_record),
    )


def _barge(db, mmsi):
    """A river barge, with a Dutch MMSI, no IMO number and our estimate of its weight. The count stored at midnight includes it, the live
    count of the port does not."""
    _ship(db, mmsi, length=135, beam=14, dwt=9000)


def _stay(db, mmsi, start_hour, end_hour, *, state="at_port", port=ROTTERDAM):
    """Hours from the start of DAY; no end: still there."""
    end = None if end_hour is None else DAY + timedelta(hours=end_hour)
    db.execute(
        "INSERT INTO vessel_state_history (id, mmsi, state, port_id, started_at, ended_at) "
        "VALUES (gen_random_uuid(), %s, %s, %s, %s, %s)", (mmsi, state, port, DAY + timedelta(hours=start_hour), end),
    )


def _midnight_count(db, inside, waiting, *, days_ago=0, port=ROTTERDAM):
    db.execute(
        "INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count) VALUES (%s, %s, %s, %s)",
        (port, (DAY - timedelta(days=days_ago)).date(), inside, waiting),
    )


def _voyage(db, mmsi, status, *, code="NLRTM", miles=500.0):
    db.execute(
        "INSERT INTO vessel_schedules (mmsi, resolved_locode, schedule_status, remaining_distance_nm) VALUES (%s, %s, %s, %s)",
        (mmsi, code, status, miles),
    )


async def test_a_ship_counts_for_the_part_of_the_day_that_it_was_there(db, session):
    for mmsi in (1, 2, 3):
        _ship(db, mmsi)
    _stay(db, 1, -30, 12)  # Left at noon
    _stay(db, 2, 6, 12, state="anchored_waiting")
    _stay(db, 2, 12, 30)  # Waited 6 hours, then at berth
    _stay(db, 3, 1, 4)  # Came and left: the count at midnight never saw it
    for mmsi, left in ((1, 12), (3, 4)):
        _stay(db, mmsi, left, None, state="in_transit_laden", port=None)
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 1, 0)

    (day,) = await record_port_day(session, DAY.date())
    assert day.average == (round((12 + 12 + 3) / 24, 2), 0.25)
    assert day.source == HISTORY


async def test_two_records_of_one_ship_count_once_on_past_days(db, session):
    _ship(db, 1, state="out_of_range", newer_record=2)
    _ship(db, 2, state="at_port")
    _stay(db, 1, -10, 18)  # Closed 6 hours after its last report at noon
    _stay(db, 2, 12, None)
    _midnight_count(db, 1, 0, days_ago=3)
    _midnight_count(db, 1, 0)

    (day,) = await record_port_day(session, DAY.date())
    assert day.average.inside == 1.0


async def test_a_stay_left_open_by_a_stop_of_the_tracker_ends_with_the_last_report(db, session):
    _ship(db, 1, state="at_port", seen=DAY + timedelta(hours=6))
    _stay(db, 1, -10, None)
    _midnight_count(db, 0, 0, days_ago=3)

    (day,) = await record_port_day(session, DAY.date())
    assert day.average.inside == 0.5


@pytest.fixture
def zones(monkeypatch):
    """Rotterdam and Sohar by distance from their position, as for ports without mapped areas."""
    async def load(_session):
        return ZoneIndex.from_rows([(25, 51.9, 4.48, None, None), (11, 24.367, 56.748, None, None)])

    monkeypatch.setattr(port_presence, "load_zones", load)


def _lies_at(db, mmsi, latitude, longitude, start_hour, end_hour):
    """Moored, with a report every hour."""
    for hour in range(start_hour, end_hour):
        db.execute(
            "INSERT INTO vessel_positions (time, mmsi, latitude, longitude, speed, nav_status) VALUES (%s, %s, %s, %s, 0, 5)",
            (DAY + timedelta(hours=hour), mmsi, latitude, longitude),
        )


def _port_with_sure_history(db, ships=60):
    """Sohar: the same ships all day, in the history, in the positions and in the count at midnight."""
    for mmsi in range(1000, 1000 + ships):
        _ship(db, mmsi)
        _stay(db, mmsi, -30, 40, port=SOHAR)
        _lies_at(db, mmsi, 24.367, 56.748, -3, 24)
    for days_ago in (3, 0):
        _midnight_count(db, ships, 0, days_ago=days_ago, port=SOHAR)


async def test_a_port_that_does_not_match_is_replayed_from_positions(db, session, zones):
    _port_with_sure_history(db)
    for mmsi in range(1, 11):
        _ship(db, mmsi, newer_record=1 if mmsi == 2 else None)
        _lies_at(db, mmsi, 51.9, 4.48, 0, 6)  # Silent from 5:00, so known until 11:00
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 30, 0)

    days = {day.port_id: day for day in await record_port_day(session, DAY.date())}
    assert days[SOHAR].source == HISTORY and days[SOHAR].average == (60, 0)
    # 1:30, 4:30, 7:30 and 10:30 of eight moments; ship 2 is an older record of ship 1
    assert days[ROTTERDAM].source == REPLAY and days[ROTTERDAM].average == (4.5, 0)


async def test_barges_are_left_out_of_the_history_but_not_of_its_check(db, session):
    for mmsi in (*range(1, 21), *range(244000021, 244000031)):
        (_barge if mmsi > 20 else _ship)(db, mmsi)
        _stay(db, mmsi, -10, 30)
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 30, 0)  # 20 ships and 10 barges
    (day,) = await record_port_day(session, DAY.date())
    assert (day.source, day.average) == (HISTORY, (20, 0))


async def test_barges_are_left_out_of_a_replay(db, session, zones):
    _port_with_sure_history(db)
    for mmsi in (*range(1, 21), *range(244000021, 244000031)):
        (_barge if mmsi > 20 else _ship)(db, mmsi)
        _lies_at(db, mmsi, 51.9, 4.48, -3, 24)
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 30, 0)
    days = {day.port_id: day for day in await record_port_day(session, DAY.date())}
    assert (days[ROTTERDAM].source, days[ROTTERDAM].average) == (REPLAY, (20, 0))


async def test_the_rule_for_barges_is_the_same_in_postgresql_and_python(db, session):
    """Of ships with the same MMSI, one is enough: the test on SQLite has them all."""
    ships = {ship[-1]: ship for ship in ALL_COMBINATIONS}
    psycopg2.extras.execute_values(
        db, f"INSERT INTO vessels ({', '.join(COLUMNS)}) VALUES %s", list(ships.values()), page_size=5000,
    )
    expected = {mmsi for mmsi, ship in ships.items() if is_shown(*ship)}
    assert 0 < len(expected) < len(ships)
    assert set((await session.execute(select(Vessel.mmsi).where(commercial_tanker_filter(Vessel)))).scalars()) == expected
    in_raw_sql = await session.execute(text(f"SELECT mmsi FROM vessels v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE}"))
    assert set(in_raw_sql.scalars()) == expected


async def test_a_day_without_reception_is_unknown_and_not_empty(db, session, zones):
    """19 December 2026: the ships at many ports went silent, and 0 was stored."""
    _port_with_sure_history(db)
    for mmsi in range(1, 9):
        _ship(db, mmsi)
        _stay(db, mmsi, -30, 20)
        _stay(db, mmsi, 20, 24, state="dark", port=None)
        _stay(db, mmsi, 24, 33, state="out_of_range", port=None)
        _stay(db, mmsi, 33, 90)
    for days_ago, count in ((3, 8), (0, 0), (-1, 8), (-2, 8)):
        _midnight_count(db, count, 0, days_ago=days_ago)
        if days_ago < 0:
            _midnight_count(db, 60, 0, days_ago=days_ago, port=SOHAR)
    db.execute("UPDATE vessel_state_history SET ended_at = %s WHERE port_id = %s", (DAY + timedelta(hours=90), SOHAR))

    sources = []
    for day in range(3):
        results = {r.port_id: r for r in await record_port_day(session, (DAY + timedelta(days=day)).date())}
        assert results[SOHAR].average == (60, 0)
        sources.append(results[ROTTERDAM].source)
    # The night before the ships are heard again at 9:00 is missing too
    assert sources == [UNKNOWN, UNKNOWN, HISTORY]


async def test_ships_that_sail_are_not_silent(db, session):
    for mmsi in range(1, 9):
        _ship(db, mmsi)
        _stay(db, mmsi, -30, 12)
        _stay(db, mmsi, 12, 20, state="in_transit_laden", port=None)
        _stay(db, mmsi, 20, 40, state="dark", port=None)
    _midnight_count(db, 8, 0, days_ago=3)
    _midnight_count(db, 0, 0)
    (day,) = await record_port_day(session, DAY.date())
    assert (day.source, day.average) == (HISTORY, (4, 0))


async def test_a_replay_that_misses_the_ships_of_a_sure_port_is_not_used(db, session, zones):
    _port_with_sure_history(db)
    db.execute("DELETE FROM vessel_positions WHERE time > %s", (DAY + timedelta(hours=8),))
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 30, 0)
    days = {day.port_id: day.source for day in await record_port_day(session, DAY.date())}
    assert days == {SOHAR: HISTORY, ROTTERDAM: UNKNOWN}


async def test_a_day_that_differs_and_cannot_be_replayed_is_unknown(db, session, zones):
    _ship(db, 1)
    _stay(db, 1, -10, 30)
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 20, 0)

    (day,) = await record_port_day(session, DAY.date())
    assert day.source == UNKNOWN
    db.execute("SELECT inside_avg, waiting_avg, data_source FROM port_presence_daily")
    assert db.fetchall() == [(None, None, UNKNOWN)]


async def test_days_in_the_old_port_areas_are_never_filled(db, session):
    """Until the evening of 3 December 2026 ports had no mapped areas, or were not followed: 8 of them showed a false 0."""
    _ship(db, 1)
    db.execute(
        "INSERT INTO vessel_state_history (id, mmsi, state, port_id, started_at) "
        "VALUES (gen_random_uuid(), 1, 'at_port', 25, '2026-11-18')"
    )
    assert await missing_days(session, date(2026, 12, 7)) == [date(2026, 12, 6), date(2026, 12, 5), date(2026, 12, 4)]
    assert await missing_days(session, date(2026, 12, 4)) == []


async def test_days_are_filled_once_and_only_when_the_history_covers_them(db, session):
    _ship(db, 1)
    _stay(db, 1, 5, 30)  # The history starts at 5:00 on DAY
    _midnight_count(db, 0, 0, days_ago=3)
    today = (DAY + timedelta(days=3)).date()
    days = [(DAY + timedelta(days=n)).date() for n in (2, 1)]
    assert await missing_days(session, today) == days
    await record_port_day(session, days[0])
    assert await missing_days(session, today) == days[1:]
    db.execute("UPDATE port_presence_daily SET shown_ships_rule = NULL")  # Stored by an older version, with other barges
    assert await missing_days(session, today) == days
    await record_port_day(session, days[0])
    assert await missing_days(session, today) == days[1:]


async def _link(db, session):
    db.execute(
        "INSERT INTO unlocode_ports (locode, name, normalized_name, country_code, region, latitude, longitude, is_anchorage) "
        "VALUES ('NLRTM', 'Rotterdam', 'ROTTERDAM', 'NL', 'x', 51.9167, 4.5, false), "
        "('OMSOH', 'Sohar', 'SOHAR', 'OM', 'x', 24.4833, 56.6167, false)"
    )
    return await link_codes_to_ports(session)


async def test_ports_added_after_the_codes_are_linked_at_the_next_start(db, session):
    assert await _link(db, session) == 2
    assert await link_codes_to_ports(session) == 0
    db.execute("SELECT locode, oil_port_id FROM unlocode_ports ORDER BY 1")
    assert db.fetchall() == [("NLRTM", ROTTERDAM), ("OMSOH", SOHAR)]
    assert await has_destination_code(session, SOHAR)
    assert not await has_destination_code(session, BONNY)


async def test_who_is_on_the_way(db, session):
    await _link(db, session)
    coming = {1: ("on_time", {}, {}), 2: ("unmapped", {}, {}), 3: ("stale_eta", {}, {}), 4: ("overdue", {"state": "dark"}, {}),
              5: ("on_time", {"speed": 0.0}, {}), 6: ("on_time", {"speed": None}, {"miles": 5.0})}
    not_coming = {
        11: ("arrived", {"speed": 0.0}, {"miles": 5.0}),
        12: ("stale_eta", {"speed": 0.1}, {}),
        13: ("stale_eta", {"speed": None}, {}),
        14: ("on_time", {"state": "at_port", "speed": 0.0}, {}),  # Still in another port
        15: ("unmapped", {"state": "dark", "speed": 0.1}, {"miles": 5.0}),  # Went silent at the port
        16: ("on_time", {"seen": NOW - timedelta(hours=49)}, {}),
        17: ("on_time", {"newer_record": 1}, {}),
    }
    for mmsi, (status, ship, voyage) in (coming | not_coming).items():
        _ship(db, mmsi, **ship)
        _voyage(db, mmsi, status, **voyage)
    assert {ship.mmsi for ship in await vessels_inbound(session, ROTTERDAM, NOW)} == set(coming)


async def test_every_run_adds_to_the_day_and_a_port_without_a_code_has_no_row(db, session):
    await _link(db, session)
    # The last count of an earlier version, on the day of the change
    db.execute("INSERT INTO port_inbound_daily (port_id, stat_date, inbound_count) VALUES (25, %s, 99)", (NOW.date(),))
    _ship(db, 1)
    _voyage(db, 1, "on_time")
    _ship(db, 9)  # Heard near Sohar, going nowhere: 0 is known there
    db.execute("UPDATE vessels SET last_lat = 24.4, last_lon = 56.8 WHERE mmsi = 9")
    assert await record_inbound_counts(session, NOW) == 2
    _ship(db, 2)
    _voyage(db, 2, "unmapped")
    await record_inbound_counts(session, NOW + timedelta(minutes=10))
    db.execute("SELECT port_id, inbound_count, inbound_sum, run_count FROM port_inbound_daily ORDER BY port_id")
    assert db.fetchall() == [(SOHAR, 0, 0, 2), (ROTTERDAM, 2, 3, 2)]


async def test_live_counts_are_compared_without_barges(db, session):
    """A port full of barges is not "quiet" because the live count leaves them out."""
    now = datetime.now(timezone.utc)
    for number in range(1, 9):  # 4 at berth and 4 waiting, half of them barges
        mmsi = 244000000 + number
        (_barge if number % 2 else _ship)(db, mmsi)
        state = "at_port" if number > 4 else "anchored_waiting"
        db.execute("UPDATE vessels SET last_seen = %s, current_port_id = 25, operational_state = %s WHERE mmsi = %s", (now, state, mmsi))
    for age in range(1, 11):
        day = now.date() - timedelta(days=age)
        db.execute("INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count) VALUES (25, %s, 200, 40)", (day,))
        # Yesterday is unknown, and the tracker was blind the day before
        ships = (None, None) if age == 1 else (99, 99) if age == 2 else (2, 2)
        db.execute("INSERT INTO port_presence_daily (port_id, stat_date, inside_avg, waiting_avg, data_source) VALUES (25, %s, %s, %s, 'history')", (day, *ships))
    db.execute(
        "INSERT INTO data_coverage_daily (stat_date, status, positions_count, distinct_vessels, active_hours, port_stats_ports) "
        "VALUES (%s, 'blind', 0, 0, 0, 0)", (now.date() - timedelta(days=2),),
    )

    (port,) = await get_port_congestion(limit=50, region=None, search=None, db=session)
    assert (port["berthed_count"], port["anchored_waiting_count"]) == (2, 2)
    assert (port["max_parallel_berths"], port["berth_utilization_pct"], port["utilization_pct"]) == (2, 100.0, 100.0)
    assert (port["history_days"], port["baseline_days"], port["prev_7d_median_waiting"]) == (8, 5, 2)
    assert await measure_port_queues(session, now) == [Measurement(ROTTERDAM, "Rotterdam", 2.0, 2.0)]


async def test_the_waits_at_the_end_of_the_day_leave_out_barges_and_parked_ships(db, session):
    for mmsi, hours in ((1, 4), (2, 10), (3, 400)):  # The third lies there for more than a week
        _ship(db, mmsi)
        _stay(db, mmsi, 24 - hours, None, state="anchored_waiting")
    _barge(db, 244000001)
    _stay(db, 244000001, 22, None, state="anchored_waiting")
    _midnight_count(db, 0, 1, days_ago=3)
    _midnight_count(db, 0, 4)
    db.execute("UPDATE vessel_state_history SET lying_since = started_at, lying_since_known = true")
    # A ship that came in unheard has no known wait
    _ship(db, 4)
    _stay(db, 4, 23, None, state="anchored_waiting")
    db.execute("UPDATE vessel_state_history SET lying_since = started_at, lying_since_known = false WHERE mmsi = 4")
    (day,) = await record_port_day(session, DAY.date())
    assert (day.median_wait_hours, day.avg_wait_hours) == (7.0, 138.0)
    db.execute("SELECT median_wait_hours, avg_wait_hours, calculation FROM port_presence_daily")
    assert db.fetchall() == [(7.0, 138.0, port_presence.CALCULATION)]


async def test_days_of_an_older_calculation_are_worked_out_again_and_shown_until_then(db, session):
    _ship(db, 1)
    _stay(db, 1, -30, 90)
    today = (DAY + timedelta(days=2)).date()
    db.execute(
        "INSERT INTO port_presence_daily (port_id, stat_date, inside_avg, waiting_avg, data_source, shown_ships_rule, calculation) "
        "SELECT 25, d::date, 1, 0, 'history', %s, %s FROM generate_series(%s::date, %s::date, '1 day') d",
        (SHOWN_SHIPS_RULE, port_presence.CALCULATION, DAY.date() - timedelta(days=5), DAY.date() + timedelta(days=1)),
    )
    assert await missing_days(session, today) == []
    db.execute("UPDATE port_presence_daily SET calculation = NULL WHERE stat_date = %s", (DAY.date(),))
    assert await missing_days(session, today) == [DAY.date()]


async def test_visits_and_waits_leave_out_barges_on_every_screen(db, session):
    """20 waits of a day by ships, and more visits of 1 hour by barges."""
    now = datetime.now(timezone.utc)
    ships, barges = range(1, 11), range(244000001, 244000031)
    for mmsi in ships:
        _ship(db, mmsi, seen=now)
    for mmsi in barges:
        _barge(db, mmsi)
    for mmsi in (*ships, *barges):
        hours = 24 if mmsi in ships else 1
        for days_ago in (3, 10):
            berth = now - timedelta(days=days_ago)
            db.execute(
                "INSERT INTO port_stays (mmsi, port_id, arrival_time, arrival_known, berth_start, wait_hours, wait_known, "
                "departure_time, departure_known) VALUES (%s, 25, %s, true, %s, %s, true, %s, true)",
                (mmsi, berth - timedelta(hours=hours), berth, hours, berth if days_ago == 3 else None),
            )
    db.execute("UPDATE vessels SET current_port_id = 25, operational_state = 'at_port' WHERE mmsi = 1")

    figures = await port_figures(session, ROTTERDAM, [], 0, now)
    assert (figures["wait_hours"]["value"], figures["wait_hours"]["samples"]) == (24, 10)
    assert (figures["time_in_port_hours"]["value"], figures["time_in_port_hours"]["samples"]) == (24, 10)
    assert await measure_port_waits(session, now) == [Measurement(ROTTERDAM, "Rotterdam", 24.0, 24.0)]
    (port,) = await get_port_congestion(limit=50, region=None, search=None, db=session)
    assert (port["finished_berthings_7d"], port["finished_avg_wait_hours_7d"]) == (10, 24)
    history = await get_port_history(ROTTERDAM, days=30, db=session)
    assert [day["berthings"] for day in history["series"]] == [10, 10, 0]
    assert history["series"][-1]["berthed_count"] == 1  # Now
    summary = await get_ports_summary(days=14, db=session)
    assert summary["global_trend"][-1]["berthed_count"] == 1


async def test_the_charts_of_past_days_show_averages_and_gaps(db, session):
    now = datetime.now(timezone.utc)
    days = [now.date() - timedelta(days=age) for age in range(10, 0, -1)]
    _ship(db, 1, seen=now, state="anchored_waiting")
    db.execute("UPDATE vessels SET current_port_id = 25, lying_since = %s, lying_since_known = true", (now - timedelta(hours=5),))
    for number, day in enumerate(days):
        known = number != 4
        db.execute(
            "INSERT INTO port_presence_daily (port_id, stat_date, inside_avg, waiting_avg, avg_wait_hours, median_wait_hours, "
            "data_source) VALUES (25, %s, %s, %s, 9, 6, %s)",
            (day, 7.26 if known else None, 2 if known else None, "replay" if number == 0 else "history" if known else "unknown"),
        )
        # The count at midnight: with barges, and 0 on the day without reception
        db.execute(
            "INSERT INTO port_daily_stats (port_id, stat_date, berthed_count, anchored_waiting_count) VALUES (25, %s, %s, 0)",
            (day, 30 if known else 0),
        )

    shown = [day.isoformat() for day in days if day != days[4]] + [now.date().isoformat()]
    history = await get_port_history(ROTTERDAM, days=30, db=session)
    assert [day["date"] for day in history["series"]] == shown
    assert (history["series"][0]["berthed_count"], history["series"][0]["median_wait_hours"]) == (7.3, 6)
    assert (history["series"][-1]["anchored_waiting_count"], history["series"][-1]["median_wait_hours"]) == (1, 5)

    for port_ids in (None, "25"):
        trends = await get_ports_trends(days=30, port_ids=port_ids, db=session)
        assert [(day["date"], day["port_id"]) for day in trends["series"]] == [(day, ROTTERDAM) for day in shown]
        assert [port["name"] for port in trends["ports"]] == ["Rotterdam"]
    assert [day["data_source"] for day in trends["series"]][:2] == ["backfill", "live"]
    assert (trends["series"][0]["total_count"], trends["series"][0]["utilization_pct"]) == (9.3, 100.0)

    trend = (await get_ports_summary(days=14, db=session))["global_trend"]
    assert [day["berthed_count"] for day in trend] == [7.3] * 4 + [None] + [7.3] * 5 + [0]


def _heard_at(db, mmsi, latitude, longitude, *, hours_ago=1.0):
    seen = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    _ship(db, mmsi, seen=seen)
    db.execute("UPDATE vessels SET last_lat = %s, last_lon = %s WHERE mmsi = %s", (latitude, longitude, mmsi))


async def test_a_port_is_heard_when_any_ship_reported_within_50_km_in_48_hours(db, session):
    db.execute("INSERT INTO ports VALUES (90, 'Date line', 0, 179.9), (91, 'Far north', 69, 33)")
    _heard_at(db, 1, 52.3, 4.48)  # 44 km from Rotterdam
    _heard_at(db, 2, 24.367, 57.3)  # 56 km from Sohar
    _heard_at(db, 3, 4.4, 7.2, hours_ago=49)  # At Bonny, too long ago
    _heard_at(db, 4, 0, -179.9)  # 22 km from the port at the date line
    _heard_at(db, 5, 69, 34)  # 40 km: a degree is short up there
    now = datetime.now(timezone.utc)
    assert await silent_ports_now(session, [ROTTERDAM, SOHAR, BONNY, 90, 91], now) == {SOHAR, BONNY}
    assert await silent_ports_now(session, [ROTTERDAM], now) == set()
    assert await silent_ports_now(session, [], now) == set()


async def test_no_screen_shows_0_at_a_port_that_we_do_not_hear(db, session):
    """Rotterdam is empty but a barge passes by. At Bonny we hear nothing."""
    now = datetime.now(timezone.utc)
    _barge(db, 244000001)
    db.execute("UPDATE vessels SET last_seen = %s, last_lat = 51.95, last_lon = 4.4", (now,))
    for port_id in (ROTTERDAM, BONNY):
        for age in range(1, 11):
            db.execute(
                "INSERT INTO port_presence_daily (port_id, stat_date, inside_avg, waiting_avg, data_source) "
                "VALUES (%s, %s, 3, 3, 'history')", (port_id, now.date() - timedelta(days=age)),
            )

    ports = {port.id: port for port in (await list_ports(limit=100, offset=0, region=None, search=None, db=session)).ports}
    assert (ports[ROTTERDAM].live_berthed_count, ports[ROTTERDAM].live_waiting_count) == (0, 0)
    assert ports[ROTTERDAM].berth_utilization_pct == 0
    assert (ports[BONNY].live_berthed_count, ports[BONNY].live_waiting_count) == (None, None)
    assert (ports[BONNY].berth_utilization_pct, ports[BONNY].avg_berthed_count) == (None, 3)

    figures = {port_id: await port_figures(session, port_id, [], 0, now) for port_id in (ROTTERDAM, BONNY)}
    assert (figures[ROTTERDAM]["inside"]["value"], figures[ROTTERDAM]["daily"][-1]["waiting"]) == (0, 0)
    assert (figures[BONNY]["inside"]["value"], figures[BONNY]["daily"][-1]["waiting"]) == (None, None)

    today = now.date().isoformat()
    last_days = {p: (await get_port_history(p, days=30, db=session))["series"][-1]["date"] for p in (ROTTERDAM, BONNY)}
    assert last_days[ROTTERDAM] == today and last_days[BONNY] < today
    # Without a value there is no alert that the ships left
    assert await measure_port_queues(session, now) == [Measurement(ROTTERDAM, "Rotterdam", 0.0, 3.0)]


async def test_a_past_day_without_ships_is_unknown_when_nothing_was_heard_near_the_port(db, session, monkeypatch):
    for port_id in (ROTTERDAM, BONNY):
        _midnight_count(db, 0, 0, days_ago=3, port=port_id)
    _ship(db, 1)
    _lies_at(db, 1, 51.95, 4.0, 5, 6)  # Passes Rotterdam
    end = DAY + timedelta(days=1)
    assert await silent_ports_before(session, [ROTTERDAM, BONNY], end) == {BONNY}
    # Heard only on a later day
    assert await silent_ports_before(session, [ROTTERDAM], DAY) == {ROTTERDAM}

    days = {day.port_id: day for day in await record_port_day(session, DAY.date())}
    assert (days[ROTTERDAM].average, days[ROTTERDAM].source) == ((0, 0), HISTORY)
    assert (days[BONNY].average, days[BONNY].source) == (None, UNKNOWN)

    # When it cannot be checked, 0 is not known either
    monkeypatch.setattr(port_presence, "silent_ports_before", _fails)
    days = {day.port_id: day for day in await record_port_day(session, DAY.date())}
    assert days[ROTTERDAM].source == UNKNOWN


async def _fails(session, *_):
    await session.execute(text("SELECT 1 / 0"))


async def test_no_ships_coming_is_unknown_at_a_port_that_we_do_not_hear(db, session):
    await _link(db, session)  # Rotterdam and Sohar
    day = NOW.date()
    db.execute(
        "INSERT INTO port_inbound_daily (port_id, stat_date, inbound_count, inbound_sum, run_count) VALUES "
        "(11, %s, 0, 0, 50), (11, %s, 0, 0, 144), (25, %s, 1, 50, 50)", (day, day - timedelta(days=1), day),
    )
    # Zeros of today go; other days and days with ships stay
    assert await record_inbound_counts(session, NOW) == 0
    db.execute("SELECT port_id, stat_date, inbound_sum, run_count FROM port_inbound_daily ORDER BY port_id")
    assert db.fetchall() == [(SOHAR, day - timedelta(days=1), 0, 144), (ROTTERDAM, day, 50, 50)]
    assert (await port_figures(session, SOHAR, [], 0, NOW))["inbound"]["value"] is None

    # Ships that we hear elsewhere count, also when we do not hear the port
    _ship(db, 1)
    _voyage(db, 1, "on_time")
    assert await record_inbound_counts(session, NOW) == 1
    assert (await port_figures(session, ROTTERDAM, [], 1, NOW))["inbound"]["value"] == 1
    assert (await port_figures(session, ROTTERDAM, [], 1, NOW))["inside"]["value"] is None

    # Heard, and nothing comes: 0
    db.execute("UPDATE vessels SET last_lat = 24.4, last_lon = 56.8")
    figures = await port_figures(session, SOHAR, [], 0, NOW)
    assert (figures["inbound"]["value"], figures["daily"][-1]["inbound"]) == (0, 0)


@pytest.fixture
async def stays(db, session, monkeypatch):
    """Runs the tracker on the test database."""
    engine = create_async_engine(_URL.set(drivername="postgresql+asyncpg"), poolclass=NullPool)

    def opened():
        return AsyncSession(engine, expire_on_commit=False)

    for module in (port_stay_tracker, cargo_detector):
        monkeypatch.setattr(module, "async_session", opened)
    monkeypatch.setattr(port_stay_tracker, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(port_stay_tracker, "busy_reason", lambda: None)
    yield PortStayTracker()
    await engine.dispose()


def _track(db, mmsi, start, *states, port=ROTTERDAM):
    """(state, hours, place) one after the other from ``start``; no hours: until now."""
    for state, hours, latitude in states:
        end = None if hours is None else start + timedelta(hours=hours)
        in_port = state in ("at_port", "anchored_waiting")
        db.execute(
            "INSERT INTO vessel_state_history (id, mmsi, state, port_id, started_at, ended_at, start_lat, start_lon) "
            "VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, %s, 4.0)", (mmsi, state, port if in_port else None, start, end, latitude),
        )
        start = end


def _rows(db, query):
    db.execute(query)
    return db.fetchall()


async def test_a_silence_does_not_restart_the_wait_on_any_screen(db, session, stays):
    now = datetime.now(timezone.utc)
    first = now - timedelta(days=20)
    # The history must be older than a week before the berths count
    _ship(db, 9, seen=first)
    _track(db, 9, first, ("in_transit_laden", 1, 50.0))
    # 1 was heard again at its place, 2 came in unheard
    for mmsi in (1, 2):
        _ship(db, mmsi, seen=now, state="anchored_waiting")
    db.execute("UPDATE vessels SET current_port_id = 25, state_since = %s WHERE mmsi < 9", (now - timedelta(hours=2),))
    _track(db, 1, now - timedelta(hours=60), ("in_transit_laden", 10, 50.0), ("anchored_waiting", 28, 52.0), ("dark", 20, 52.0),
           ("anchored_waiting", None, 52.001))
    _track(db, 2, now - timedelta(hours=60), ("in_transit_laden", 38, 50.0), ("dark", 20, 51.0), ("anchored_waiting", None, 52.0))
    # 3 was at berth for 40 hours with a silence in it, after a wait of 10
    _ship(db, 3, seen=now)
    _track(db, 3, now - timedelta(hours=80), ("in_transit_laden", 10, 50.0), ("anchored_waiting", 10, 52.0), ("at_port", 15, 52.0),
           ("dark", 10, 52.0), ("at_port", 15, 52.0), ("in_transit_ballast", None, 52.1))
    await stays.run_once()

    vessels = {v["mmsi"]: v for v in (await get_port_vessels(ROTTERDAM, limit=10, db=session))["vessels"]}
    assert (round(vessels[1]["wait_hours"]), vessels[1]["wait_known"]) == (50, True)
    assert (round(vessels[2]["wait_hours"]), vessels[2]["wait_known"]) == (2, False)
    (port,) = await get_port_congestion(limit=50, region=None, search=None, db=session)
    assert (port["anchored_waiting_count"], port["wait_known_count"], round(port["median_wait_hours"])) == (2, 1, 50)
    assert (port["finished_berthings_7d"], port["finished_avg_wait_hours_7d"]) == (1, 10)
    figures = await port_figures(session, ROTTERDAM, [], 0, now)
    assert (figures["time_in_port_hours"]["value"], figures["time_in_port_hours"]["samples"]) == (50, 1)

    # What we heard is still there, and a second run changes nothing
    assert _rows(db, "SELECT count(*), count(*) FILTER (WHERE state = 'dark') FROM vessel_state_history") == [(14, 3)]
    before = _rows(db, "SELECT * FROM port_stays ORDER BY 1, 3")
    await stays.run_once()
    assert _rows(db, "SELECT * FROM port_stays ORDER BY 1, 3") == before


async def test_cargo_and_the_wait_of_the_price_model_do_not_change(db, session, stays):
    """The two halves of a visit stay two port calls, with the cargo that belongs to them."""
    now = datetime.now(timezone.utc)
    begin = now - timedelta(days=20)
    for mmsi in range(1, 7):
        _ship(db, mmsi, seen=now, dwt=100000)
        _track(db, mmsi, begin, ("in_transit_laden", 300, 50.0), ("at_port", 20, 52.0), ("dark", 10, 52.0), ("at_port", 20, 52.0),
               ("in_transit_ballast", None, 53.0))
        for hours, draft in ((299, 14.0), (321, 11.0), (351, 8.0)):
            db.execute(
                "INSERT INTO vessel_positions (time, mmsi, latitude, longitude, speed, draft) VALUES (%s, %s, 52, 4, 0, %s)",
                (begin + timedelta(hours=hours), mmsi, draft),
            )

    async def measure():
        db.execute("TRUNCATE port_calls, cargo_events, port_berthings CASCADE")
        await cargo_detector.CargoDetector().detect()
        db.execute(
            "INSERT INTO port_berthings (id, mmsi, port_id, arrival_time, berth_start, wait_hours, arrival_known) "
            "SELECT gen_random_uuid(), mmsi, p.id, now(), now() - interval '1 day', mmsi, true FROM vessels, ports p WHERE p.id < 90 "
            "UNION ALL SELECT gen_random_uuid(), mmsi, x, now(), now() - interval '1 day', 5, true FROM vessels, generate_series(90, 92) x"
        )
        calls = _rows(db, "SELECT mmsi, arrival_time, departure_time, draft_in, draft_out, outcome FROM port_calls ORDER BY 1, 2")
        cargo = _rows(db, "SELECT mmsi, event_type::text, estimated_volume_barrels, created_at FROM cargo_events ORDER BY 1, 4")
        wait_index = await port_wait_index_hours(session, now)
        await session.rollback()  # Or the next TRUNCATE waits for it
        return calls, cargo, wait_index

    db.execute("INSERT INTO ports VALUES (90, 'a', 0, 0), (91, 'b', 0, 0), (92, 'c', 0, 0)")
    before = await measure()
    assert len(before[0]) == 12 and len(before[1]) == 12 and before[2] is not None
    await stays.run_once()
    assert _rows(db, "SELECT count(*) FROM port_stays") == [(6,)]
    assert await measure() == before


async def test_a_ship_that_lay_in_the_port_in_a_silence_counts_for_the_day(db, session, stays):
    """Silent from 4:00 to 16:00: in the port all day. The count at midnight stays as it was."""
    for mmsi in range(1, 11):
        _ship(db, mmsi)
        _track(db, mmsi, DAY - timedelta(hours=30), ("in_transit_laden", 6, 50.0), ("at_port", 28, 52.0), ("dark", 12, 52.0),
               ("at_port", 40, 52.0), ("in_transit_ballast", None, 53.0))
    _midnight_count(db, 0, 0, days_ago=3)
    _midnight_count(db, 10, 0)
    (before,) = await record_port_day(session, DAY.date())
    assert (before.average, before.source) == (None, UNKNOWN)
    await stays.run_once()
    (day,) = await record_port_day(session, DAY.date())
    assert (day.average, day.source) == ((10, 0), HISTORY)


async def test_the_last_days_are_done_again_until_they_are_final(db, session):
    _ship(db, 1)
    _stay(db, 1, -200, 300)
    now = DAY + timedelta(hours=30)  # DAY ended 6 hours ago
    today, day = now.date(), DAY.date()
    for age, updated_at in ((1, now - timedelta(hours=5)), (2, now - timedelta(hours=13)), (3, now - timedelta(hours=1)), (4, now)):
        db.execute(
            "INSERT INTO port_presence_daily (port_id, stat_date, inside_avg, waiting_avg, data_source, shown_ships_rule, calculation, "
            "updated_at) VALUES (25, %s, 1, 0, 'history', %s, %s, %s)",
            (today - timedelta(days=age), SHOWN_SHIPS_RULE, port_presence.CALCULATION, updated_at),
        )
    old = [day - timedelta(days=n) for n in range(4, 6)]
    found = await missing_days(session, today, now)
    assert day not in found and day - timedelta(days=1) in found
    assert day - timedelta(days=2) not in found and old[0] in found
