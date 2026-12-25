"""The parts of the data checks that need no database. Their queries are tested in tests/data_checks."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.data_checks import runner
from app.services.data_checks.checks import CHECKS, CRITICAL, HOURLY, NEW_ROWS, NIGHTLY, WARNING, DataCheck
from app.services.incident_detector import DATA_CHECK_LABEL
from tests.data_checks.cases import CASES

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


def _check(group=HOURLY, severity=WARNING):
    return DataCheck("x", group, severity, "Text", "SELECT 1")


def test_every_check_has_a_case():
    names = [check.name for check in CHECKS]
    assert len(names) == len(set(names))
    assert set(CASES) == set(names), "Every data check needs a case with good and bad rows in tests/data_checks/cases.py"
    for name, case in CASES.items():
        assert case.good and case.bad and case.found > 0, name


def test_checks_are_complete_and_bounded():
    for check in CHECKS:
        assert len(check.name) <= 64 and check.description.endswith("."), check.name
        assert check.severity in (WARNING, CRITICAL), check.name
        assert (":since" in check.sql and ":until" in check.sql) == (check.group is NEW_ROWS), check.name
        if "vessel_positions" in check.sql:  # Its history is huge, so a query must say from when it reads
            assert "time >" in check.sql, check.name


def test_observing_is_the_default():
    assert Settings.model_fields["DATA_CHECKS_OBSERVE_ONLY"].default is True


def test_label_does_not_start_the_triage_agent():
    workflow = (Path(__file__).resolve().parents[3] / ".github/workflows/incident-triage.yml").read_text()
    assert "contains(github.event.issue.labels.*.name, 'auto-incident')" in workflow
    assert DATA_CHECK_LABEL not in workflow


@pytest.mark.parametrize(
    "group, minutes_since_last_run, due",
    [(NEW_ROWS, 15, True), (NEW_ROWS, 3, False), (HOURLY, 45, False), (HOURLY, 58, True), (HOURLY, None, True)],
)
def test_day_schedule(group, minutes_since_last_run, due):
    last = None if minutes_since_last_run is None else NOW - timedelta(minutes=minutes_since_last_run)
    assert runner.is_due(_check(group), last, NOW) is due


@pytest.mark.parametrize(
    "month, utc, last_run_hours_ago, due",
    [
        (12, "02:29", 24, False), (12, "02:31", 24, True),  # 04:30 in winter
        (7, "01:29", 24, False), (7, "01:31", 24, True),  # and in summer
        (12, "02:46", 0.25, False),  # Once a night
        (12, "05:00", 26, True),  # Tried again after busy rounds
        (12, "12:00", 48, False), (12, "12:00", None, False),  # Never by day, also right after a deploy
        (12, "03:00", None, True),
    ],
)
def test_night_schedule(month, utc, last_run_hours_ago, due):
    now = datetime.fromisoformat(f"2026-{month:02}-20T{utc}+00:00")
    last = None if last_run_hours_ago is None else now - timedelta(hours=last_run_hours_ago)
    assert runner.is_due(_check(NIGHTLY), last, now) is due


def _alarms(check, statuses):
    last, alarms = None, []
    for i, status in enumerate(statuses):
        last = SimpleNamespace(**runner.follow_up(check, status, last, NOW + timedelta(hours=i)))
        alarms.append(last.alarm)
    return alarms, last


def test_alarm_needs_two_failed_runs_in_a_row():
    alarms, last = _alarms(_check(), ["failed", "passed", "failed", "failed", "failed", "passed"])
    assert alarms == [False, False, False, True, True, False]
    assert last.failing_since is None
    assert _alarms(_check(), ["passed", "failed", "failed"])[1].failing_since == NOW + timedelta(hours=1)


def test_first_backlog_of_the_sts_scan_opens_no_issue():
    """It takes less than a day, so it can fail one night but not two."""
    check = next(check for check in CHECKS if check.name == "sts_recordings_not_joined")
    assert check.group is NIGHTLY and check.severity == WARNING
    assert _alarms(check, ["failed", "passed"])[0] == [False, False]
    assert _alarms(check, ["failed", "failed"])[0] == [False, True]


def test_broken_counts_as_not_passed():
    assert _alarms(_check(), ["broken", "failed"])[0] == [False, True]
    assert _alarms(_check(severity=CRITICAL), ["broken", "broken"])[0] == [False, True]
    assert _alarms(_check(severity=CRITICAL), ["failed"])[0] == [True]


def test_check_of_new_rows_needs_a_clean_hour():
    alarms, _ = _alarms(_check(NEW_ROWS), ["failed", "failed", "passed", "passed", "passed", "passed"])
    assert alarms == [False, True, True, True, True, False]


def _server(**changes):
    return {"mem_total_gb": 3.73, "mem_available_gb": 0.87, "load_avg_1m": 0.2, "cpu_count": 2} | changes


@pytest.mark.parametrize(
    "server, busy", [({}, False), ({"mem_available_gb": 0.2}, True), ({"load_avg_1m": 4.0}, True), ({"mem_total_gb": 0, "mem_available_gb": 0}, False)]
)
def test_busy_server(monkeypatch, server, busy):
    monkeypatch.setattr(runner, "collect_server_resources", lambda: _server(**server))
    assert (runner.busy_reason() is not None) is busy


async def test_busy_round_does_not_touch_the_database(monkeypatch, caplog):
    monkeypatch.setattr(runner, "collect_server_resources", lambda: _server(mem_available_gb=0.1))
    monkeypatch.setattr(runner, "create_async_engine", lambda *a, **k: pytest.fail("connected"))
    assert await runner.run_due_checks(NOW) == []
    assert "skipped this round: only 102 MB of memory is free" in caplog.text


def test_error_text_has_no_query_and_no_secret():
    error = SimpleNamespace(orig=None)
    assert runner._error_text(ValueError("first\nsecond")) == "ValueError: first"
    error = Exception("[SQL: SELECT secret]")
    error.orig = Exception("canceling statement due to statement timeout\nDETAIL: x")
    assert runner._error_text(error) == "canceling statement due to statement timeout"
    assert "hunter2" not in runner._error_text(Exception("no connection to postgresql://admin:hunter2@db:5432/x"))
