"""The daily fleet numbers from stored positions, on a real PostgreSQL."""

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from app.api.global_oil_features import get_fleet_movement, get_global_oil_snapshots
from app.config import settings
from app.models import FleetMovementDaily
from app.services import fleet_movement
from app.services.fleet_movement import load_ships_of_day, missing_days, record_day
from app.services.port_wait_tracker import port_wait_index_hours

DAY = date(2026, 12, 20)
MIDNIGHT = datetime(2026, 12, 20, tzinfo=timezone.utc)
SEA_TANKER, RIVER_BARGE = 477000000, 244000000


def add_ship(db, mmsi, **columns):
    columns = {"mmsi": mmsi, "ship_type": 80, "length": 250, "beam": 44, "last_seen": MIDNIGHT} | columns
    names = ", ".join(columns)
    db.execute(f"INSERT INTO vessels ({names}) VALUES ({', '.join(['%s'] * len(columns))})", tuple(columns.values()))


def add_position(db, mmsi, hour, speed, draft=None, minute=0):
    db.execute(
        "INSERT INTO vessel_positions (time, mmsi, latitude, longitude, speed, draft) VALUES (%s, %s, 25, 57, %s, %s)",
        (MIDNIGHT + timedelta(hours=hour, minutes=minute), mmsi, speed, draft),
    )


async def test_one_value_per_ship_with_each_hour_once(db, session):
    add_ship(db, SEA_TANKER)
    for minute in (0, 20, 40):
        add_position(db, SEA_TANKER, 3, 14, minute=minute)
    add_position(db, SEA_TANKER, 5, 10, draft=14.0)
    add_position(db, SEA_TANKER, 6, 102.3)  # No speed known
    add_position(db, SEA_TANKER, 7, 0.1)
    add_position(db, SEA_TANKER, 24, 1)  # The next day
    ship = (await load_ships_of_day(session, DAY))[SEA_TANKER]
    assert ship == (3, 2, 12.0, "laden")


async def test_river_barges_are_left_out_and_a_new_mmsi_is_the_same_ship(db, session):
    add_ship(db, RIVER_BARGE, length=110, beam=11)
    add_ship(db, SEA_TANKER)
    add_ship(db, SEA_TANKER + 1, superseded_by_mmsi=SEA_TANKER)
    add_position(db, RIVER_BARGE, 1, 8)
    add_position(db, SEA_TANKER + 1, 1, 8)
    add_position(db, SEA_TANKER, 9, 12)
    ships = await load_ships_of_day(session, DAY)
    assert {mmsi: ship.moving_speed for mmsi, ship in ships.items()} == {SEA_TANKER: 10.0}


@pytest.fixture
def few_ships(monkeypatch):
    monkeypatch.setattr(fleet_movement, "MIN_SHIPS", 1)


async def test_a_day_is_stored_once_and_unknown_is_not_zero(db, session, few_ships):
    add_ship(db, SEA_TANKER)
    add_position(db, SEA_TANKER, -20, 11)
    add_position(db, SEA_TANKER, 4, 12)
    now = MIDNIGHT + timedelta(days=1, hours=2)
    assert await missing_days(session, now) == [DAY, DAY - timedelta(days=1)]
    assert await missing_days(session, now - timedelta(hours=1, minutes=30)) == [DAY - timedelta(days=1)]

    known = {}
    for day in (DAY, DAY - timedelta(days=1)):
        await record_day(session, day, known)
    assert len(known) == 2 and await missing_days(session, now) == []
    row = await session.get(FleetMovementDaily, DAY)
    assert (row.ships_heard, row.moving_speed_kn, row.same_ships_speed_change_kn) == (1, 12.0, 1.0)
    # Nothing was stored about gaps, states and berths yet
    assert row.new_ais_gaps is row.waiting_ships is row.port_wait_hours is None


async def test_gaps_and_states_leave_out_barges(db, session, few_ships):
    for mmsi, size in ((SEA_TANKER, {}), (RIVER_BARGE, {"length": 110, "beam": 11})):
        add_ship(db, mmsi, **size)
        add_position(db, mmsi, 4, 12)
        for hour in (-30, 5):
            db.execute(
                "INSERT INTO ais_gaps (id, mmsi, gap_start, gap_end, status) VALUES (gen_random_uuid(), %s, %s, %s, 'resolved')",
                (mmsi, MIDNIGHT + timedelta(hours=hour), MIDNIGHT + timedelta(hours=hour + 8)),
            )
            db.execute(
                "INSERT INTO vessel_state_history (id, mmsi, state, started_at) VALUES (gen_random_uuid(), %s, 'anchored_waiting', %s)",
                (mmsi, MIDNIGHT + timedelta(hours=hour)),
            )
    await record_day(session, DAY)
    row = await session.get(FleetMovementDaily, DAY)
    assert (row.new_ais_gaps, row.ended_ais_gaps, row.ended_gap_hours_avg, row.waiting_ships) == (1, 1, 8.0, 1)
    assert row.floating_storage_ships is None  # The ships have states for less than a week


async def test_a_blind_day_is_unknown(db, session, few_ships):
    add_ship(db, SEA_TANKER)
    add_position(db, SEA_TANKER, 4, 12)
    db.execute("INSERT INTO data_coverage_daily (stat_date, status, positions_count, distinct_vessels, active_hours, "
               "port_stats_ports) VALUES (%s, 'blind', 1, 1, 1, 1)", (DAY,))
    assert set(await record_day(session, DAY)) == {None}


async def test_waits_with_and_without_barges(db, session):
    for port in range(1, 6):
        db.execute("INSERT INTO ports (id, name, latitude, longitude) VALUES (%s, %s, 1, 1)", (port, f"Port {port}"))
    for mmsi, size, wait in ((SEA_TANKER, {}, 40), (RIVER_BARGE, {"length": 110, "beam": 11}, 2)):
        add_ship(db, mmsi, **size)
        for port in range(1, 6):
            for n in range(5):
                berth = MIDNIGHT - timedelta(hours=10 * n + port)
                db.execute(
                    "INSERT INTO port_berthings (id, mmsi, port_id, arrival_time, berth_start, wait_hours, arrival_known, "
                    "source) VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, true, 'history')",
                    (mmsi, port, berth - timedelta(hours=wait), berth, wait),
                )
    assert await port_wait_index_hours(session, MIDNIGHT) == 21.0
    assert await port_wait_index_hours(session, MIDNIGHT, shown_ships_only=True) == 40.0


async def test_the_api_marks_a_change_of_coverage(db, session):
    today = datetime.now(timezone.utc).date()
    for age, ships in ((3, 1000), (2, 1050), (1, 2400)):
        db.execute("INSERT INTO fleet_movement_daily (day, ships_heard, shown_ships_rule, calculation) VALUES (%s, %s, 2, 1)",
                   (today - timedelta(days=age), ships))
    days = await get_fleet_movement(days=30, db=session)
    assert [(day.ships_heard, day.is_coverage_step) for day in days] == [(2400, True), (1050, False), (1000, False)]


async def test_the_market_page_shows_the_speed_of_ships_that_sail(db, session):
    today = datetime.now(timezone.utc).date()
    for age, ships, knots in ((2, 1000, 10.4), (1, 2400, 10.6)):
        day = today - timedelta(days=age)
        db.execute("INSERT INTO oil_market_snapshots (snapshot_date, total_active_vessels) VALUES (%s, 5000)", (day,))
        db.execute("INSERT INTO fleet_movement_daily (day, ships_heard, moving_speed_kn, shown_ships_rule, calculation) "
                   "VALUES (%s, %s, %s, 3, 1)", (day, ships, knots))
    db.execute("INSERT INTO oil_market_snapshots (snapshot_date, total_active_vessels) VALUES (%s, 5000)", (today,))
    days = await get_global_oil_snapshots(days=30, db=session)
    # Today is not finished, so it has no speed yet
    assert [(day.avg_fleet_speed, day.is_coverage_step) for day in days] == [(None, False), (10.6, True), (10.4, False)]
    # The first day of a shorter chart still knows the day before
    assert [day.is_coverage_step for day in await get_global_oil_snapshots(days=1, db=session)] == [False, True]


def test_the_migration_empties_the_old_speed_and_the_downgrade_returns_it(db):
    file = Path(__file__).parents[2] / "migrations/versions/20270117_add_fleet_movement_daily.py"
    spec = importlib.util.spec_from_file_location("add_fleet_movement_daily", file)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(settings.DATABASE_URL.replace("+asyncpg", ""))
    db.execute("ALTER TABLE oil_market_snapshots ADD COLUMN IF NOT EXISTS avg_fleet_speed FLOAT")
    db.execute("INSERT INTO oil_market_snapshots (snapshot_date, total_active_vessels, avg_fleet_speed) VALUES "
               "('2026-12-19', 5000, 4.56), ('2026-12-20', 5100, NULL)")

    def speeds_after(direction):
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            getattr(migration, direction)()
        db.execute("SELECT total_active_vessels, avg_fleet_speed FROM oil_market_snapshots ORDER BY snapshot_date")
        return db.fetchall()

    try:
        assert speeds_after("upgrade") == [(5000, None), (5100, None)]
        assert speeds_after("downgrade") == [(5000, 4.56), (5100, None)]
        speeds_after("upgrade")  # The table is back for the other tests
    finally:
        engine.dispose()
