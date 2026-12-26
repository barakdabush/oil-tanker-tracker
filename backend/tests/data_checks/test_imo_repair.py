"""The migration that repairs IMO numbers with two extra zeros, on a real PostgreSQL."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from app.config import settings
from app.services import ship_records
from app.utils.mmsi_mid import is_valid_imo, read_imo

_FILE = Path(__file__).parents[2] / "migrations/versions/20270112_repair_imo_extra_zeros.py"
NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
MAY = datetime(2026, 5, 4, tzinfo=timezone.utc)


@pytest.fixture
def migration(db):
    spec = importlib.util.spec_from_file_location("repair_imo_extra_zeros", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine(settings.DATABASE_URL.replace("+asyncpg", ""))

    def run(direction):
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            getattr(module, direction)()

    yield run
    engine.dispose()


def add_ship(db, mmsi, imo, name="SHIP", length=183, last_seen=NOW):
    db.execute(
        "INSERT INTO vessels (mmsi, imo, name, length, beam, ship_type, created_at, last_seen) "
        "VALUES (%s, %s, %s, %s, 32, 80, %s, %s)",
        (mmsi, imo, name, length, MAY - timedelta(days=9), last_seen),
    )


def add_identity(db, mmsi, imo, name="SHIP", first=MAY, last=NOW):
    db.execute("INSERT INTO vessel_identities VALUES (%s, %s, %s, 'ais', %s, %s)", (mmsi, imo, name, first, last))


def stored(db):
    db.execute("SELECT mmsi, imo FROM vessels ORDER BY mmsi")
    ships = dict(db.fetchall())
    db.execute("SELECT mmsi, imo, name, first_seen, last_seen FROM vessel_identities ORDER BY 1, 2, 3")
    return ships, db.fetchall()


def test_only_numbers_with_two_extra_zeros_are_repaired(db, migration):
    numbers = [
        921525600, 105116100, 921525610, 921525700, 999000000, 249115000, 123456700, 555555500, 300000300,
        92152560, 9215256, 9215257, 0, None, *range(940000000, 940010000, 100),
    ]
    for i, number in enumerate(numbers):
        add_ship(db, 211000001 + i, number)
    migration("upgrade")
    ships, _ = stored(db)
    assert ships == {211000001 + i: read_imo(number) for i, number in enumerate(numbers)}
    assert ships[211000001] == 9215256 and ships[211000003] == 921525610


def test_everything_can_be_put_back(db, migration):
    add_ship(db, 257514000, 921525600)
    add_identity(db, 257514000, 921525600)
    add_ship(db, 338879000, 971020600)  # Sent the right number before
    add_identity(db, 338879000, 9710206, first=MAY, last=MAY)
    add_identity(db, 338879000, 0)
    db.execute("INSERT INTO data_repair_undo VALUES ('vessels', '257514000', '{\"draft\": 1}')")
    before = stored(db)

    migration("upgrade")
    ships, identities = stored(db)
    assert ships == {257514000: 9215256, 338879000: 9710206}
    assert {row[:2] for row in identities} == {(257514000, 9215256), (338879000, 9710206), (338879000, 0)}
    migration("downgrade")
    assert stored(db) == before
    db.execute("SELECT table_name FROM data_repair_undo")
    assert db.fetchall() == [("vessels",)]  # Of the repair of the drafts


def test_undo_keeps_what_a_ship_sent_since(db, migration):
    add_ship(db, 257514000, 921525600)
    migration("upgrade")
    db.execute("UPDATE vessels SET imo = 9308778")
    db.execute("UPDATE vessel_identities SET last_seen = last_seen + interval '1 hour'")
    migration("downgrade")
    ships, identities = stored(db)
    assert ships == {257514000: 9308778} and [row[1] for row in identities] == [9215256]


@pytest.mark.parametrize("other_imo", [9215256, 921525600])
def test_a_number_of_a_ship_of_another_size_is_left(db, migration, caplog, other_imo):
    add_ship(db, 257514000, 921525600, name="BOW SPRING")
    add_identity(db, 257514000, 921525600)
    add_ship(db, 211000002, other_imo, length=90)
    before = stored(db)
    with caplog.at_level("WARNING"):
        migration("upgrade")
    assert stored(db) == before
    assert "9215256 belongs to a ship of another size: BOW SPRING (MMSI 257514000)" in caplog.text


def test_a_number_that_another_size_sent_before_is_left(db, migration):
    add_ship(db, 257514000, 921525600)
    add_ship(db, 211000002, None, length=90)
    add_identity(db, 211000002, 9215256)
    migration("upgrade")
    assert stored(db)[0][257514000] == 921525600


async def test_two_records_of_one_ship_are_counted_once(db, session, migration):
    add_ship(db, 352004212, 964646700, "ZHONG DA YOU 16", length=105, last_seen=MAY)
    add_identity(db, 352004212, 964646700, "ZHONG DA YOU 16", last=MAY)
    add_ship(db, 533134088, 964646700, "RANIA RENA 101", length=105)
    assert await ship_records.find_replaced_records(session) == {}
    await session.rollback()
    migration("upgrade")
    assert is_valid_imo(stored(db)[0][533134088])
    assert (await ship_records.find_replaced_records(session))[352004212].mmsi == 533134088
