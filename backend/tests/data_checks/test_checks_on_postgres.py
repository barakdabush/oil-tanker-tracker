"""The queries of the checks, on a real PostgreSQL."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg2.extras
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services.data_checks import runner
from app.services.data_checks.checks import _HULL_DWT, _STS_SHOWN, CHECKS, HOURLY, NEW_ROWS, WARNING, DataCheck, _valid_imo
from app.services.destination_resolver import load_ports_from_file
from app.services.sts_event_filter import load_valid_sts_events
from app.utils.cargo import estimate_dwt_from_dimensions
from app.utils.mmsi_mid import is_valid_imo
from tests.data_checks.cases import CASES, ship, sts

BY_NAME = {check.name: check for check in CHECKS}


@pytest.fixture(autouse=True)
def _never_busy(monkeypatch):
    monkeypatch.setattr(runner, "busy_reason", lambda: None)


async def run(check, now=None, last=None):
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return await runner.run_check(conn, check, last, now or datetime.now(timezone.utc))
    finally:
        await engine.dispose()


@pytest.mark.parametrize("name", CASES)
async def test_check_passes_good_data_and_finds_bad_data(db, name):
    case = CASES[name]
    for sql in case.good:
        db.execute(sql)
    result = await run(BY_NAME[name])
    assert (result["status"], result["error"], result["examples"]) == ("passed", None, [])
    for sql in case.bad:
        db.execute(sql)
    result = await run(BY_NAME[name])
    assert (result["status"], result["error"], result["bad_rows"]) == ("failed", None, case.found)


async def test_events_that_the_app_hides_are_not_checked(db):
    """The rule in SQL gives the same answer as load_valid_sts_events()."""
    ports = load_ports_from_file()
    psycopg2.extras.execute_values(
        db, "INSERT INTO unlocode_ports (locode, name, normalized_name, country_code, region, latitude, longitude, is_anchorage) VALUES %s",
        [(p.locode, p.name, p.name, p.country_code, p.region, p.latitude, p.longitude, p.is_anchorage) for p in ports],
    )
    db.execute("""INSERT INTO ports (name, latitude, longitude, berth_boundary) VALUES
        ('Zone', 10, -31, ST_GeomFromText('MULTIPOLYGON(((-30.5 10, -30.4 10, -30.4 10.1, -30.5 10.1, -30.5 10)))', 4326))""")
    for sql in (
        ship(211000001), ship(211000002), ship(211000003, length=40, beam=8), ship(211000004, length=110, beam=11),
        ship(990000001), ship(990000002, last_lat=1, last_lon=1),
    ):
        db.execute(sql)
    # Seen live near ports on 2026-12-25, then both sides of each distance, and a zone. NULL = unknown place
    places = [
        (37.5656, -0.9594), (51.9307, 4.1991), (1.3241, 104.1632), (51.4536, 3.6711), (10, -30), (10, -30.83), (10, -30.80),
        (10.05, -30.45), ("NULL", "NULL"), (0.05, 179.99), (0.05, -179.99),
        *((p.latitude + 0.0898 * share, p.longitude) for p in ports[::900] for share in (0.5, 0.98, 1.02, 2)),
    ]
    for lat, lon in places:
        db.execute(sts(211000001, 211000002, lat=lat, lon=lon))
    db.execute(sts(211000001, 211000002, lat=37.5656, lon=-0.9594, detection_rule="'anchorage'"))
    # Far apart, as many meetings at one spot are taken for GPS spoofing
    for i, other in enumerate((211000003, 211000004, 990000001, 990000002)):
        db.execute(sts(211000001, other, lat=20 + i, lon=-40))
        db.execute(sts(other, 211000001, lat=20 + i, lon=-45))

    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        shown = await load_valid_sts_events(session, start=datetime(2020, 1, 1, tzinfo=timezone.utc), deduplicate=False)
    await engine.dispose()
    db.execute(f"SELECT e.id FROM sts_events e WHERE {_STS_SHOWN}")
    in_sql = {row[0] for row in db.fetchall()}
    assert in_sql == {str(event.id) for event in shown}
    assert 10 < len(in_sql) < len(places)


async def test_sts_check_skips_an_event_in_port(db):
    for sql in (
        ship(211000001), ship(211000002, imo=9308065), ship(211000003, imo=9308065),
        "INSERT INTO ports (name, latitude, longitude) VALUES ('Port', 20, 60)",
        sts(211000002, 211000003, lat=20.05, lon=60),
    ):
        db.execute(sql)
    assert (await run(BY_NAME["sts_ship_with_itself"]))["status"] == "passed"
    db.execute(sts(211000002, 211000003, lat=20.5, lon=60))
    assert (await run(BY_NAME["sts_ship_with_itself"]))["bad_rows"] == 1


async def test_hull_formula_is_the_one_of_the_app(db):
    sizes = [
        (85, 11), (110, 12), (150, 23), (183, 32), (229, 42), (250, 44), (299, 50), (330, 60), (44, 250), (250, 1),
        (250, 90), (400, 80), (64, None), (64, 0),
    ]
    for length, beam in sizes:
        db.execute(f"SELECT round(({_HULL_DWT})::numeric, -2) FROM (SELECT %s::float8 AS length, %s::float8 AS beam) v", (length, beam))
        assert float(db.fetchone()[0]) == pytest.approx(estimate_dwt_from_dimensions(length, beam), abs=100), (length, beam)


async def test_imo_rule_is_the_one_of_the_app(db):
    numbers = [20, 0, 1234567, 1310720, 2222222, 5555555, 9308065, 9308066, 9280885, 1000019, 3000003, 99999999, *range(9400000, 9400100)]
    for number in numbers:
        db.execute(f"SELECT {_valid_imo('imo')} FROM (SELECT {number}::bigint AS imo) v")
        assert db.fetchone()[0] is is_valid_imo(number), number


async def test_a_check_that_takes_too_long_is_broken_and_not_passed(db):
    result = await run(DataCheck("sleeps", replace(HOURLY, timeout_s=1), WARNING, "", "SELECT pg_sleep(60)"))
    assert result["status"] == "broken" and result["bad_rows"] is None
    assert "statement timeout" in result["error"]
    assert result["duration_ms"] < 3000


async def test_a_check_with_a_wrong_query_is_broken_and_the_next_one_still_runs(db):
    wrong = DataCheck("wrong", HOURLY, WARNING, "", "SELECT * FROM no_such_table")
    fine = DataCheck("fine", HOURLY, WARNING, "", "SELECT 1 WHERE false")
    results = await runner.run_due_checks(checks=[wrong, fine])
    assert [r["status"] for r in results] == ["broken", "passed"]
    assert "no_such_table" in results[0]["error"]


async def test_a_check_can_not_write(db):
    db.execute(ship(211000001))
    db.execute("CREATE OR REPLACE FUNCTION wipe() RETURNS int AS 'DELETE FROM vessels RETURNING 1' LANGUAGE sql")
    result = await run(DataCheck("writes", HOURLY, WARNING, "", "SELECT wipe()"))
    assert result["status"] == "broken" and "read-only" in result["error"]
    db.execute("SELECT count(*) FROM vessels")
    assert db.fetchone() == (1,)


async def test_reads_a_limited_number_of_rows(db):
    result = await run(DataCheck("many", HOURLY, WARNING, "", "SELECT * FROM generate_series(1, 5000) AS n"))
    assert result["bad_rows"] == runner.MAX_BAD_ROWS
    assert len(result["examples"]) == runner.MAX_EXAMPLES


async def test_new_rows_are_read_once_and_without_a_hole(db):
    """Each run starts where the last good one ended, also after a broken run."""
    window = DataCheck("window", NEW_ROWS, WARNING, "", "SELECT CAST(:since AS timestamptz) AS a, CAST(:until AS timestamptz) AS b")
    broken = DataCheck("window", NEW_ROWS, WARNING, "", "SELECT 1 / 0")
    start = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    last, windows = None, []
    for minutes, check in ((0, window), (15, window), (30, broken), (45, window), (24 * 60, window)):
        result = await run(check, start + timedelta(minutes=minutes), last)
        last = SimpleNamespace(**result)
        for example in result["examples"]:
            windows.append([(datetime.fromisoformat(example[key]) - start) / timedelta(minutes=1) + 10 for key in "ab"])
    # After the long stop at the end only the last 6 hours are read
    assert windows == [[-15, 0], [0, 15], [15, 45], [24 * 60 - 6 * 60, 24 * 60]]


async def test_round_stores_results_and_respects_the_schedule(db):
    now = datetime.now(timezone.utc).replace(hour=12)  # Not at night
    first = {r["check_name"] for r in await runner.run_due_checks(now)}
    assert first == {c.name for c in CHECKS if c.group.name != "nightly"}
    second = {r["check_name"] for r in await runner.run_due_checks(now + timedelta(minutes=15))}
    assert second == {c.name for c in CHECKS if c.group is NEW_ROWS}
    db.execute("SELECT count(*), count(DISTINCT check_name) FROM data_check_runs")
    assert db.fetchone() == (len(first) + len(second), len(first))
    db.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND application_name = ''")
    assert db.fetchone() == (0,)  # The connection is closed after the round
