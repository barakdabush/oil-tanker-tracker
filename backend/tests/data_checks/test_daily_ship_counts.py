"""Floating storage and possibly dark ships per day, on a real PostgreSQL."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.models import FleetMovementDaily, OilMarketSnapshot
from app.services import global_oil_feature_builder, vessel_state_classifier
from app.services.daily_ship_counts import count_floating_storage, count_possibly_dark
from tests.data_checks.cases import ship

STORAGE, BARGE = 477000001, 244000001
NOW = datetime.now(timezone.utc)
TODAY = NOW.date()


@pytest.fixture
async def jobs_use_the_test_database(db, monkeypatch):
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    for module in (global_oil_feature_builder, vessel_state_classifier):
        monkeypatch.setattr(module, "async_session", lambda: AsyncSession(engine, expire_on_commit=False))
    yield
    await engine.dispose()


def day(age: int):
    return TODAY - timedelta(days=age)


def _state(mmsi, state, began_days_ago, ended_days_ago=None, cargo="laden"):
    ended = "NULL" if ended_days_ago is None else f"now() - interval '{ended_days_ago} days'"
    return (
        "INSERT INTO vessel_state_history (id, mmsi, state, cargo_status, started_at, ended_at, start_lat, start_lon) VALUES "
        f"(gen_random_uuid(), {mmsi}, '{state}', '{cargo}', now() - interval '{began_days_ago} days', {ended}, 10, 60)"
    )


def _gap(mmsi, began_days_ago, ended_days_ago=None, reason="silent_inside_coverage", status=None):
    ended = "NULL" if ended_days_ago is None else f"now() - interval '{ended_days_ago} days'"
    status = status or ("dark" if ended_days_ago is None else "resolved")
    reason = "NULL" if reason is None else f"'{reason}'"
    return (
        "INSERT INTO ais_gaps (id, mmsi, gap_start, gap_end, status, silence_reason, spoofing_suspected) VALUES "
        f"(gen_random_uuid(), {mmsi}, now() - interval '{began_days_ago} days', {ended}, '{status}', {reason}, false)"
    )


def _lying_loaded(db, days):
    db.execute(ship(
        STORAGE, last_lat=10, last_lon=60, last_speed=0.2, draft=16, min_draft=8, max_draft=16.5,
        operational_state="'idle_drifting'", state_since=f"now() - interval '{days} days'",
    ))


async def test_floating_storage_stays_floating_storage(db, jobs_use_the_test_database):
    """Its new name started a new week, so five minutes later it was no longer floating storage."""
    _lying_loaded(db, 8)
    db.execute(_state(STORAGE, "idle_drifting", 8))
    classifier = vessel_state_classifier.VesselStateClassifier()
    for _ in range(3):
        await classifier.classify_all()
        db.execute("SELECT operational_state, extract(day FROM now() - state_since) FROM vessels")
        assert db.fetchall() == [("floating_storage", 8)]


async def test_small_ships_gas_carriers_and_ships_in_port_are_not_floating_storage(db, session, jobs_use_the_test_database):
    """All of these were counted on 30 December 2026: 65 ships, of which 9 were large oil tankers outside a port."""
    lying = {
        "last_lat": 10, "last_lon": 60, "last_speed": 0.1, "draft": 16, "min_draft": 8, "max_draft": 16.5,
        "operational_state": "'floating_storage'", "state_since": "now() - interval '9 days'",
    }
    ships = {
        STORAGE: {},
        STORAGE + 1: {"length": 183, "beam": 32, "draft": 12, "max_draft": 12.5, "min_draft": 6},
        STORAGE + 2: {"is_gas_carrier": "true"},
        STORAGE + 3: {"last_lat": 59.896, "last_lon": 10.735},  # Oslo
    }
    for mmsi, columns in ships.items():
        db.execute(ship(mmsi, **(lying | columns)))
        db.execute(_state(mmsi, "floating_storage", 9))
    db.execute(f"UPDATE vessel_state_history SET start_lat = 59.896, start_lon = 10.735 WHERE mmsi = {STORAGE + 3}")
    assert (await count_floating_storage(session, day(1), day(1))) == {day(1): 1}
    await vessel_state_classifier.VesselStateClassifier().classify_all()
    db.execute("SELECT mmsi - %s, operational_state FROM vessels ORDER BY mmsi", (STORAGE,))
    assert db.fetchall() == [(0, "floating_storage"), (1, "idle_drifting"), (2, "idle_drifting"), (3, "idle_drifting")]


async def test_the_week_goes_on_after_a_short_silence_and_after_a_restart(db, jobs_use_the_test_database):
    _lying_loaded(db, 3)  # The clock as the old rule left it
    for period in (("idle_drifting", 9, 4), ("out_of_range", 4, 3), ("idle_drifting", 3)):
        db.execute(_state(STORAGE, *period))
    classifier = vessel_state_classifier.VesselStateClassifier()
    await classifier.classify_all()
    await classifier.classify_all()
    db.execute("SELECT operational_state FROM vessels")
    assert db.fetchall() == [("floating_storage",)]


async def test_days_with_floating_storage(db, session):
    db.execute(ship(STORAGE, last_seen="now()"))
    db.execute(ship(BARGE, length=110, beam=11))
    db.execute(ship(STORAGE + 1))
    db.execute(ship(STORAGE + 2, last_seen="now() - interval '5 days'"))
    db.execute(_state(STORAGE + 1, "in_transit_laden", 30))  # States are known from here on
    db.execute(_state(BARGE, "idle_drifting", 20))
    db.execute(_state(STORAGE, "idle_drifting", 10, 2))
    db.execute(_state(STORAGE + 2, "idle_drifting", 20))  # Never ended, but not heard for five days
    counts = await count_floating_storage(session, day(40), TODAY)
    assert min(counts) == day(22)  # The first week with states, and all days before it, are unknown
    assert [counts[day(age)] for age in (14, 13, 8, 3, 2, 1)] == [0, 1, 1, 1, 1, 0]


async def test_days_with_possibly_dark_ships(db, session):
    for number in range(5):
        db.execute(ship(STORAGE + number))
    db.execute(ship(BARGE, length=110, beam=11))
    db.execute(_gap(STORAGE, 12, 10))  # The first reason that was stored
    db.execute(_gap(STORAGE + 1, 6, 4))
    db.execute(_gap(STORAGE + 1, 5.9, 4.1))  # The same ship
    db.execute(_gap(STORAGE + 2, 6, 4, reason="silent_near_port"))
    db.execute(_gap(STORAGE + 3, 3))
    db.execute(_gap(STORAGE + 4, 3, 2.9))  # Under six hours
    db.execute(_gap(BARGE, 6))
    db.execute(_gap(STORAGE + 2, 40, 30, reason=None))
    counts = await count_possibly_dark(session, day(60), TODAY, NOW)
    assert min(counts) == day(9)  # Before it, no reason was stored, so those days are unknown and not 0
    assert [counts[day(age)] for age in (8, 5, 1, 0)] == [0, 1, 1, 1]


async def test_nothing_is_known_without_reasons_or_states(db, session):
    assert await count_possibly_dark(session, day(5), TODAY, NOW) == {}
    assert await count_floating_storage(session, day(5), TODAY) == {}


async def test_stored_days_are_repaired_and_the_old_values_kept(db, session, jobs_use_the_test_database):
    db.execute(ship(STORAGE))
    db.execute(_state(STORAGE, "idle_drifting", 20))
    db.execute(_gap(STORAGE, 12, 10))
    db.execute(_gap(STORAGE, 3))
    for age in (30, 2):
        db.execute(f"INSERT INTO oil_market_snapshots (snapshot_date, dark_vessels_count, floating_storage_count) VALUES ('{day(age)}', 1800, 0)")
        db.execute(f"INSERT INTO fleet_movement_daily (day, floating_storage_ships, shown_ships_rule, calculation) VALUES ('{day(age)}', 0, 3, 1)")
    db.execute(f"INSERT INTO data_repair_undo VALUES ('oil_market_snapshots', '{day(2)}', '{{\"avg_fleet_speed\": 4.5}}')")
    builder = global_oil_feature_builder.GlobalOilFeatureBuilder()
    assert await builder.recompute_ship_history() == 2
    assert await builder.recompute_ship_history() == 0

    snapshots = [await session.get(OilMarketSnapshot, day(age)) for age in (30, 2)]
    assert [(s.dark_vessels_count, s.floating_storage_count) for s in snapshots] == [(None, None), (1, 1)]
    assert [(await session.get(FleetMovementDaily, day(age))).floating_storage_ships for age in (30, 2)] == [None, 1]
    db.execute("SELECT old_values FROM data_repair_undo ORDER BY row_key")
    old = {"dark_vessels_count": 1800, "floating_storage_count": 0}
    assert [row[0] for row in db.fetchall()] == [old, {"avg_fleet_speed": 4.5} | old]
