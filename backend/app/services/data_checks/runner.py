"""Runs the data checks (checks.py) and keeps their results.

Easy on the database: one connection, one check at a time, read-only with a time limit, and nothing
while the server is busy. The connection is closed after each round, as PostgreSQL connections keep growing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Collection
from datetime import datetime, timedelta, timezone
from datetime import time as clock_time
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.system import collect_server_resources
from app.config import settings
from app.models import DataCheckRun
from app.services.data_checks.checks import CHECKS, CRITICAL, NEW_ROWS, NIGHTLY, DataCheck
from app.services.db_log_handler import redact_secrets
from app.services.incident_detector import sanitize_for_markdown

logger = logging.getLogger(__name__)

PASSED, FAILED, BROKEN = "passed", "failed", "broken"

MAX_BAD_ROWS = 1000  # Reading more would tell nothing new
MAX_EXAMPLES = 5
FAILS_TO_ALARM = 2

_ROUND_EVERY_S = 15 * 60
_STARTUP_DELAY_S = 3 * 60
_SLACK = timedelta(minutes=5)  # A round can start a little early compared with the last one
_NIGHT_ZONE = ZoneInfo("Asia/Jerusalem")
_NIGHT_START = clock_time(4, 30)
_NIGHT_LENGTH = timedelta(hours=4)  # A night round skipped by a busy server is tried again until then
_ARRIVAL_DELAY = timedelta(minutes=10)  # Positions can be stored some minutes after their own time
_MAX_NEW_ROWS_PERIOD = timedelta(hours=6)  # After a long stop, older rows are not checked
_KEEP_RESULTS = timedelta(days=30)
_MAX_LOAD_PER_CPU = 1.5


def busy_reason() -> Optional[str]:
    """Why the server has no room for checks now; None when it has."""
    server = collect_server_resources()
    available_mb = server["mem_available_gb"] * 1024
    if server["mem_total_gb"] and available_mb < settings.DATA_CHECKS_MIN_AVAILABLE_MB:
        return f"only {available_mb:.0f} MB of memory is free"
    load = server["load_avg_1m"] / server["cpu_count"]
    if load > _MAX_LOAD_PER_CPU:
        return f"the processor load is {load:.1f} per CPU"
    return None


def is_due(check: DataCheck, last_run: Optional[datetime], now: datetime) -> bool:
    if check.group is NIGHTLY:
        local = now.astimezone(_NIGHT_ZONE)
        start = datetime.combine(local.date(), _NIGHT_START, _NIGHT_ZONE)
        return start <= local < start + _NIGHT_LENGTH and (last_run is None or last_run < start)
    return last_run is None or now - last_run >= check.group.every - _SLACK


def follow_up(check: DataCheck, status: str, last: Optional[Any], now: datetime) -> dict[str, Any]:
    """The columns that depend on earlier runs. ``alarm`` turns on after two failed or broken runs
    in a row, or one failed run of a critical check, and off after enough clean ones."""
    was_on = bool(last and last.alarm)
    if status == PASSED:
        passed = (last.passed_in_a_row if last else 0) + 1
        alarm = was_on and passed < check.group.passes_to_close
        return {
            "failed_in_a_row": 0, "passed_in_a_row": passed,
            "failing_since": last.failing_since if alarm else None, "alarm": alarm,
        }
    failed = (last.failed_in_a_row if last else 0) + 1
    at_once = check.severity == CRITICAL and status == FAILED
    return {
        "failed_in_a_row": failed, "passed_in_a_row": 0,
        "failing_since": (last and last.failing_since) or now,
        "alarm": was_on or at_once or failed >= FAILS_TO_ALARM,
    }


async def load_latest_runs(db: Any) -> dict[str, Any]:
    """``{check name: its last run}`` of every current check. Takes a session or a connection."""
    runs = DataCheckRun.__table__
    query = (
        select(runs)
        .where(runs.c.check_name.in_([check.name for check in CHECKS]))
        .distinct(runs.c.check_name)
        .order_by(runs.c.check_name, runs.c.started_at.desc())
    )
    return {row.check_name: row for row in (await db.execute(query)).all()}


def _plain(value: Any) -> Any:
    """A value that JSON can hold; NaN and infinity can't be stored as numbers."""
    return str(value) if isinstance(value, float) and not math.isfinite(value) else value


def _error_text(error: Exception) -> str:
    """The first line of the database's own message, without the query and without secrets."""
    message = str(getattr(error, "orig", None) or f"{type(error).__name__}: {error}")
    return redact_secrets(message.split("\n")[0])[:300]


async def run_check(conn: AsyncConnection, check: DataCheck, last: Optional[Any], now: datetime) -> dict[str, Any]:
    """Run one check and return its result as a row of ``data_check_runs``."""
    result: dict[str, Any] = {
        "check_name": check.name, "started_at": now, "bad_rows": None, "examples": [], "error": None,
        "checked_until": last.checked_until if last else None,
    }
    params, until = {}, None
    if check.group is NEW_ROWS:
        until = now - _ARRIVAL_DELAY
        since = result["checked_until"] or until - check.group.every
        params = {"since": max(since, until - _MAX_NEW_ROWS_PERIOD), "until": until}
    started = time.monotonic()
    try:
        async with conn.begin():
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            # One processor and little memory per query, whatever the server allows
            await conn.execute(text(
                f"SELECT set_config('statement_timeout', '{check.group.timeout_s}s', true), "
                "set_config('TimeZone', 'UTC', true), set_config('work_mem', '16MB', true), "
                "set_config('max_parallel_workers_per_gather', '0', true)"
            ))
            query = text(f"SELECT * FROM ({check.sql}) AS bad LIMIT {MAX_BAD_ROWS}")
            rows = (await conn.execute(query, params)).mappings().all()
        examples = [{key: _plain(value) for key, value in row.items()} for row in rows[:MAX_EXAMPLES]]
        result |= {
            "status": FAILED if rows else PASSED,
            "bad_rows": len(rows),
            "examples": json.loads(json.dumps(examples, default=str)),
            "checked_until": until,
        }
    except Exception as e:
        result |= {"status": BROKEN, "error": _error_text(e)}
    result["duration_ms"] = round((time.monotonic() - started) * 1000)
    return result | follow_up(check, result["status"], last, now)


def _fenced(content: str) -> str:
    return f"```text\n{sanitize_for_markdown(content, 3000)}\n```"


def describe_result(check: DataCheck, run: Any) -> str:
    """Markdown about a failed run, for a GitHub issue. Ship names are sent by anyone, so they are only
    ever shown inside the code block."""
    if run.status == BROKEN:
        found = f"**The check itself is broken**: it could not run, so nobody knows if the data is right.\n\n{_fenced(run.error)}"
    else:
        more = "or more " if run.bad_rows >= MAX_BAD_ROWS else ""
        examples = "\n".join(json.dumps(row, ensure_ascii=False) for row in run.examples)
        found = f"**{run.bad_rows}** {more}bad rows. Up to {MAX_EXAMPLES} examples:\n\n{_fenced(examples)}"
    return (
        f"{check.description}\n\n{found}\n\n"
        f"Failing since {run.failing_since:%Y-%m-%d %H:%M} UTC, last checked {run.started_at:%Y-%m-%d %H:%M} UTC. "
        f"Runs {check.group.name}, severity {check.severity}."
    )


def _log(result: dict[str, Any]) -> None:
    name, took = result["check_name"], f"in {result['duration_ms']} ms"
    if result["status"] == PASSED:
        logger.info(f"Data check {name}: passed {took}")
    elif result["status"] == FAILED:
        logger.warning(f"Data check {name}: {result['bad_rows']} bad rows {took}, such as {result['examples']}")
    else:
        logger.warning(f"Data check {name} is broken, it could not run: {result['error']} ({took})")


async def run_due_checks(
    now: Optional[datetime] = None, checks: Collection[DataCheck] = CHECKS
) -> list[dict[str, Any]]:
    """One round. A check skipped because the server is busy stays due, so the next round runs it."""
    now = now or datetime.now(timezone.utc)
    busy = busy_reason()
    if busy:
        logger.warning(f"Data checks skipped this round: {busy}")
        return []
    results: list[dict[str, Any]] = []
    slowest = max(check.group.timeout_s for check in checks)
    engine = create_async_engine(
        settings.DATABASE_URL, poolclass=NullPool, connect_args={"timeout": 15, "command_timeout": slowest + 15}
    )
    try:
        async with engine.connect() as conn:
            async with conn.begin():
                latest = await load_latest_runs(conn)
            for check in checks:
                last = latest.get(check.name)
                if not is_due(check, last and last.started_at, now):
                    continue
                busy = busy_reason() if results else None
                if busy:
                    logger.warning(f"Data checks stopped before {check.name}: {busy}")
                    break
                result = await run_check(conn, check, last, now)
                _log(result)
                async with conn.begin():
                    await conn.execute(insert(DataCheckRun), [result])
                results.append(result)
            if results:
                async with conn.begin():
                    await conn.execute(delete(DataCheckRun).where(DataCheckRun.started_at < now - _KEEP_RESULTS))
    finally:
        await engine.dispose()
    return results


class DataCheckRunner:
    async def run_periodic(self) -> None:
        if not settings.DATA_CHECKS_ENABLED:
            logger.info("Data checks disabled (DATA_CHECKS_ENABLED=false).")
            return
        if settings.DATA_CHECKS_OBSERVE_ONLY:
            logger.info("Data checks only observe: results are stored, no GitHub issue is opened.")
        await asyncio.sleep(_STARTUP_DELAY_S)
        while True:
            try:
                await run_due_checks()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Data check round failed: {_error_text(e)}")
            await asyncio.sleep(_ROUND_EVERY_S)
