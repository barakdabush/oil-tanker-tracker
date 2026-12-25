"""The queries of the checks, on a real PostgreSQL."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services.data_checks import runner
from app.services.data_checks.checks import _HULL_DWT, CHECKS, HOURLY, NEW_ROWS, WARNING, DataCheck, _valid_imo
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


async def test_unjoined_recordings_are_no_problem_before_the_column_exists(db):
    db.execute("ALTER TABLE sts_events DROP COLUMN IF EXISTS meeting_id")
    try:
        for sql in (ship(211000001), ship(211000002), sts(211000001, 211000002, hours_ago=40)):
            db.execute(sql)
        result = await run(BY_NAME["sts_recordings_not_joined"])
        assert (result["status"], result["error"]) == ("passed", None)
    finally:
        db.execute("ALTER TABLE sts_events ADD COLUMN meeting_id UUID")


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
