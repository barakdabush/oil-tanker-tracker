"""From failed runs to one GitHub issue and back, with a real database and a pretend GitHub."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.system import get_data_checks
from app.config import settings
from app.services import incident_detector
from app.services.data_checks import checks as checks_module
from app.services.data_checks import runner
from app.services.data_checks.checks import CRITICAL, HOURLY, NEW_ROWS, WARNING, DataCheck

NOON = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
FAILS = "SELECT 'Name @someone ```' AS name"
PASSES = "SELECT 1 WHERE false"


class PretendGitHub:
    def __init__(self):
        self.issues = {}  # number: {title, body, labels, comments, state, closed_at}

    async def create_issue(self, title, body, labels):
        self.issues[len(self.issues) + 1] = {
            "title": title, "body": body, "labels": labels, "comments": [], "state": "open", "closed_at": None
        }
        return len(self.issues)

    async def find_open_issue_by_fingerprint(self, fingerprint, label="auto-incident"):
        return next((n for n, i in self.issues.items() if i["state"] == "open" and label in i["labels"] and fingerprint in i["body"]), None)

    async def get_issue_status(self, number):
        return self.issues[number]["state"], self.issues[number]["closed_at"]

    async def add_comment(self, number, body):
        self.issues[number]["comments"].append(body)
        return True

    async def close_issue(self, number, comment=None):
        self.issues[number]["comments"].append(comment)
        self.issues[number]["state"] = "closed"
        return True


class Clock(datetime):
    current = NOON

    @classmethod
    def now(cls, tz=None):
        return cls.current


@pytest.fixture
async def world(db, monkeypatch):
    """``await world(now, sql)`` runs one check with that query and then the incident detector."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    detector = incident_detector.IncidentDetector()
    detector._client = github = PretendGitHub()
    monkeypatch.setattr(detector, "_collect_anomaly_signals", lambda session: _none())
    monkeypatch.setattr(incident_detector, "async_session", sessions)
    monkeypatch.setattr(incident_detector, "datetime", Clock)
    monkeypatch.setattr(runner, "busy_reason", lambda: None)
    monkeypatch.setattr(settings, "DATA_CHECKS_OBSERVE_ONLY", False)

    async def step(now, sql, group=HOURLY, severity=WARNING, name="my_check"):
        check = DataCheck(name, group, severity, "Something is wrong with the data.", sql)
        monkeypatch.setattr(checks_module, "CHECKS", (check,))
        monkeypatch.setattr(runner, "CHECKS", (check,))
        result, = await runner.run_due_checks(now, checks=(check,))
        Clock.current = now + timedelta(minutes=1)
        await detector.run_once()
        return result

    step.github, step.sessions, step.detector = github, sessions, detector
    yield step
    await engine.dispose()


async def _none():
    return []


async def test_two_failed_runs_open_one_issue_and_a_pass_closes_it(world):
    issues = world.github.issues
    await world(NOON, FAILS)
    assert issues == {}
    # The detector runs more often than the check: the same result must not count twice
    for minutes in (10, 20, 30):
        Clock.current = NOON + timedelta(minutes=minutes)
        await world.detector.run_once()
    assert issues == {}

    await world(NOON + timedelta(hours=1), FAILS)
    assert len(issues) == 1
    issue = issues[1]
    assert issue["labels"] == ["data-check"]  # Not auto-incident, which starts the agent
    assert issue["title"] == "[data] my_check"
    assert "Something is wrong with the data." in issue["body"] and "**1** bad rows" in issue["body"]
    assert "Failing since 2026-12-25 12:00 UTC" in issue["body"]
    assert "@someone" not in issue["body"] and issue["body"].count("```") == 2

    for hour in range(2, 24):
        await world(NOON + timedelta(hours=hour), FAILS)
    assert len(issues) == 1 and issue["comments"] == []
    for hour in range(24, 30):
        await world(NOON + timedelta(hours=hour), FAILS)
    assert len(issues) == 1 and len(issue["comments"]) == 1 and "Still failing" in issue["comments"][0]

    await world(NOON + timedelta(hours=30), PASSES)
    assert issue["state"] == "closed" and "passes again" in issue["comments"][-1]

    # It comes back later: again two runs, then a new issue
    await world(NOON + timedelta(hours=40), FAILS)
    assert len(issues) == 1
    await world(NOON + timedelta(hours=41), FAILS)
    assert len(issues) == 2 and "Failing since 2026-12-27 04:00 UTC" in issues[2]["body"]


async def test_failing_now_and_then_opens_nothing(world):
    for hour in range(6):
        await world(NOON + timedelta(hours=hour), FAILS if hour % 2 else PASSES)
    assert world.github.issues == {}


async def test_critical_opens_at_once_but_a_broken_check_needs_two_runs(world):
    await world(NOON, FAILS, severity=CRITICAL)
    assert len(world.github.issues) == 1
    await world(NOON, "SELECT 1 / 0", severity=CRITICAL, name="other_check")
    assert len(world.github.issues) == 1
    await world(NOON + timedelta(hours=1), "SELECT 1 / 0", severity=CRITICAL, name="other_check")
    assert "check itself is broken" in world.github.issues[2]["body"] and "division by zero" in world.github.issues[2]["body"]


async def test_check_of_new_rows_closes_after_a_clean_hour(world):
    times = [NOON + timedelta(minutes=15 * i) for i in range(6)]
    await world(times[0], FAILS, group=NEW_ROWS)
    await world(times[1], FAILS, group=NEW_ROWS)
    for now in times[2:5]:
        await world(now, PASSES, group=NEW_ROWS)
        assert world.github.issues[1]["state"] == "open"
    await world(times[5], PASSES, group=NEW_ROWS)
    assert world.github.issues[1]["state"] == "closed" and len(world.github.issues) == 1


async def test_issue_closed_by_hand_opens_again_only_after_another_failed_run(world):
    await world(NOON, FAILS, severity=CRITICAL)
    world.github.issues[1] |= {"state": "closed", "closed_at": NOON + timedelta(minutes=5)}
    for hours in range(1, 26):
        await world(NOON + timedelta(hours=hours), FAILS, severity=CRITICAL)
    assert len(world.github.issues) == 2


async def test_issue_of_a_removed_check_closes(world):
    await world(NOON, FAILS, severity=CRITICAL)
    await world(NOON + timedelta(hours=1), PASSES, name="other_check")
    assert world.github.issues[1]["state"] == "closed"


async def test_observation_mode_stores_results_and_opens_nothing(world, monkeypatch):
    monkeypatch.setattr(settings, "DATA_CHECKS_OBSERVE_ONLY", True)
    for hour in range(3):
        await world(NOON + timedelta(hours=hour), FAILS, severity=CRITICAL)
    assert world.github.issues == {}
    async with world.sessions() as session:
        answer = await get_data_checks(session)
    check, = answer["checks"]
    assert answer["observe_only"] is True
    assert (check["status"], check["bad_rows"], check["failing_since"]) == ("failed", 1, NOON)
    assert check["last_run_at"] == NOON + timedelta(hours=2)


async def test_many_failing_checks_leave_room_for_incidents(world, monkeypatch):
    """Each kind has its own daily limit."""
    monkeypatch.setattr(settings, "INCIDENT_MAX_ISSUES_PER_DAY", 1)
    await world(NOON, FAILS, severity=CRITICAL)
    await world(NOON, FAILS, severity=CRITICAL, name="other_check")
    assert len([i for i in world.github.issues.values() if i["labels"] == ["data-check"]]) == 1
    signal = incident_detector.Signal("f" * 32, "service_down", "backend", "down", "down", None)
    async with world.sessions() as session:
        for _ in range(2):
            await world.detector._upsert(session, signal, Clock.current)
            await session.flush()
        await world.detector._notify(session, Clock.current)
        await session.commit()
    assert [i["labels"][0] for i in world.github.issues.values()] == ["data-check", "auto-incident"]
