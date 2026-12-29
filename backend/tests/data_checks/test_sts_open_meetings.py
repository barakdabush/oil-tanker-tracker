"""Transfers that are going on, from the detector to the dashboard, on a real PostgreSQL."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.analytics import get_dashboard
from app.services import sts_detector
from tests.data_checks.cases import ship

A, B = 311000001, 311000002
ALONGSIDE = {"last_lon": -30.0, "last_speed": 0.2, "operational_state": "'idle_drifting'"}


@pytest.fixture
def meeting(db, session, monkeypatch):
    """Two tankers alongside each other in mid-ocean, and a clock for the detector."""
    monkeypatch.setattr(sts_detector, "_active_encounters", {})
    monkeypatch.setattr(sts_detector, "async_session", async_sessionmaker(session.bind))
    db.execute(ship(A, last_lat=10.0, **ALONGSIDE))
    db.execute(ship(B, last_lat=10.0003, **ALONGSIDE))  # 33 metres

    async def run_after(minutes: int) -> int:
        """Let time pass by moving the past, run the detector, and read the dashboard."""
        past = timedelta(minutes=minutes)
        for encounter in sts_detector._active_encounters.values():
            for key in ("start_time", "last_together", "contact_since"):
                encounter[key] = encounter[key] and encounter[key] - past
        for table, columns in (
            ("sts_open_meetings", ("started_at", "last_together_at")), ("sts_events", ("start_time", "end_time")),
        ):
            db.execute(f"UPDATE {table} SET " + ", ".join(f"{c} = {c} - interval '{minutes} minutes'" for c in columns))
        await sts_detector.STSDetector().detect()
        return (await get_dashboard(db=session)).ongoing_sts_events

    return run_after


def _stored(db) -> list[tuple]:
    db.execute("SELECT vessel_a_mmsi, vessel_b_mmsi FROM sts_events")
    return db.fetchall()


async def test_a_meeting_counts_while_it_goes_on_and_is_stored_when_it_ends(db, meeting):
    assert [await meeting(0), await meeting(10), await meeting(10)] == [0, 0, 0]  # Can still be two ships that pass
    assert [await meeting(10), await meeting(10)] == [1, 1]
    assert _stored(db) == []  # The reason why the count of open rows in sts_events was always 0

    db.execute(f"UPDATE vessels SET last_lat = 11 WHERE mmsi = {B}")
    await meeting(10)
    assert await meeting(70) == 0  # Large pairs may swing apart for an hour before the detector closes them
    assert _stored(db) == [(A, B)]


async def test_a_restart_of_the_detector_does_not_lose_the_meeting(db, meeting):
    for minutes in (0, 10, 10, 10):
        await meeting(minutes)
    sts_detector._active_encounters.clear()
    assert await meeting(10) == 1
    db.execute("SELECT now() - started_at > interval '39 minutes' FROM sts_open_meetings")
    assert db.fetchall() == [(True,)]


async def test_a_detector_that_stands_still_confirms_nothing(db, session, meeting):
    for minutes in (0, 10, 10, 10):
        await meeting(minutes)
    db.execute("UPDATE sts_open_meetings SET last_together_at = now() - interval '2 hours'")
    assert (await get_dashboard(db=session)).ongoing_sts_events == 0


async def test_two_records_of_one_ship_are_one_meeting(db, session):
    db.execute(ship(A))
    db.execute(ship(B))
    db.execute(ship(B + 1, superseded_by_mmsi=B))
    for other in (B, B + 1):
        db.execute(
            "INSERT INTO sts_open_meetings (vessel_a_mmsi, vessel_b_mmsi, started_at, last_together_at) "
            f"VALUES ({A}, {other}, now() - interval '3 hours', now())"
        )
    assert (await get_dashboard(db=session)).ongoing_sts_events == 1
