"""Port calls of ships that are silent at the berth, on a real database."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services import cargo_detector, global_oil_feature_builder, late_call_drafts
from app.services.cargo_detector import CargoDetector

SHIP = 311000001
EMPTY, FULL = 8.6, 14.2


@pytest.fixture
def houston(db, monkeypatch):
    """An empty Aframax and the port she calls at."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    for module in (cargo_detector, late_call_drafts, global_oil_feature_builder):
        monkeypatch.setattr(module, "async_session", lambda: AsyncSession(engine, expire_on_commit=False))
    db.execute("INSERT INTO ports (id, name, country, latitude, longitude) VALUES (1, 'Houston', 'USA', 29.7, -95.2)")
    db.execute(f"INSERT INTO vessels (mmsi, length, beam, dwt, dwt_source, last_seen) VALUES ({SHIP}, 250, 44, 115000, 'registry', now())")
    return db


def _state(db, state, start_h, end_h):
    port = 1 if state == "at_port" else "NULL"
    end = "NULL" if end_h is None else f"now() - interval '{end_h} hours'"
    db.execute(f"""
        INSERT INTO vessel_state_history (id, mmsi, state, port_id, started_at, ended_at, start_lat, start_lon)
        VALUES (gen_random_uuid(), {SHIP}, '{state}', {port}, now() - interval '{start_h} hours', {end}, 29.7, -95.2)
    """)


def _draft(db, hours_ago, draft):
    db.execute(f"INSERT INTO vessel_positions (time, mmsi, latitude, longitude, draft) VALUES (now() - interval '{hours_ago} hours', {SHIP}, 29.7, -95.2, {draft})")


def _stored(db):
    db.execute("SELECT p.outcome, p.draft_in, p.draft_out, e.event_type FROM port_calls p LEFT JOIN cargo_events e ON e.id = p.cargo_event_id ORDER BY p.arrival_time")
    return db.fetchall()


async def _detect():
    await CargoDetector().detect(datetime.now(timezone.utc) - timedelta(days=10))


async def test_the_draft_in_is_not_the_draft_she_leaves_with(houston):
    _draft(houston, 100, EMPTY)  # sailing in, then silent
    _draft(houston, 39.5, FULL)  # heard again as she leaves
    _state(houston, "at_port", 40, 39)
    _state(houston, "in_transit_laden", 39, None)

    await _detect()

    assert _stored(houston) == [("loading", EMPTY, FULL, "loading")]


async def test_a_stay_split_by_a_silence_is_one_loading(houston):
    _draft(houston, 100, EMPTY)
    _draft(houston, 40, FULL)
    _state(houston, "at_port", 100, 94)
    _state(houston, "out_of_range", 94, 41)
    _state(houston, "at_port", 41, 39)
    _state(houston, "in_transit_laden", 39, None)

    await _detect()

    assert _stored(houston) == [("loading", EMPTY, FULL, "loading")]


async def test_a_stored_call_grows_when_the_ship_is_heard_again(houston):
    _draft(houston, 200, EMPTY)
    _state(houston, "at_port", 200, 194)
    _state(houston, "out_of_range", 194, None)
    await _detect()  # silent for more than four days: recorded as it is
    assert _stored(houston) == [("no_draft", EMPTY, None, None)]

    houston.execute("UPDATE vessel_state_history SET ended_at = now() - interval '105 hours' WHERE state = 'out_of_range'")
    _draft(houston, 104, FULL)
    _state(houston, "at_port", 105, 103)
    _state(houston, "in_transit_laden", 103, None)
    await _detect()

    assert _stored(houston) == [("loading", EMPTY, FULL, "loading")]


async def test_stored_halves_are_joined_once_and_the_old_rows_are_kept(houston):
    _draft(houston, 100, EMPTY)
    _draft(houston, 40, FULL)
    _state(houston, "at_port", 100, 94)
    _state(houston, "out_of_range", 94, 41)
    _state(houston, "at_port", 41, 39)
    _state(houston, "in_transit_laden", 39, None)
    for arrival, departure, draft_in in ((100, 94, EMPTY), (41, 39, FULL)):  # as the old rules stored them
        outcome, draft_out = ("no_draft", "NULL") if draft_in == EMPTY else ("no_change", FULL)
        houston.execute(f"""
            INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, draft_in, draft_out, outcome)
            SELECT gen_random_uuid(), {SHIP}, 1, started_at, started_at, ended_at, {draft_in}, {draft_out}, '{outcome}'
            FROM vessel_state_history WHERE state = 'at_port' ORDER BY started_at {'ASC' if draft_in == EMPTY else 'DESC'} LIMIT 1
        """)

    await late_call_drafts.correct_split_calls()
    await late_call_drafts.correct_split_calls()

    assert _stored(houston) == [("loading", EMPTY, FULL, "loading")]
    houston.execute("SELECT count(*) FROM data_repair_undo WHERE table_name = 'joined_port_calls'")
    assert houston.fetchone() == (2,)
    houston.execute("SELECT rows_changed FROM data_repairs WHERE name = 'silent_stay_calls'")
    assert houston.fetchall() == [(1,)]


def _old_call(db, arrival_h, departure_h, outcome="no_change", drafts=(FULL, FULL), event=None):
    values = ", ".join("NULL" if d is None else str(d) for d in drafts)
    db.execute(f"""
        INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, draft_in, draft_out, outcome, cargo_event_id)
        SELECT gen_random_uuid(), {SHIP}, 1, now() - interval '{arrival_h} hours', now() - interval '{arrival_h} hours',
            now() - interval '{departure_h} hours', {values}, '{outcome}', {f"'{event}'" if event else 'NULL'}
    """)


def _old_event(db, departure_h):
    db.execute(f"""
        INSERT INTO cargo_events (id, mmsi, port_id, event_type, departure_time, estimated_volume_barrels)
        VALUES ('00000000-0000-0000-0000-000000000001', {SHIP}, 1, 'loading', now() - interval '{departure_h} hours', 500000)
    """)
    return "00000000-0000-0000-0000-000000000001"


async def test_a_stay_longer_than_the_read_window_is_not_stored_twice(houston):
    _draft(houston, 36 * 24 + 1, EMPTY)
    _draft(houston, 40, FULL)
    _state(houston, "at_port", 36 * 24, 35 * 24)  # ended before the 21 days read ahead of the window
    _state(houston, "out_of_range", 35 * 24, 32 * 24)
    _state(houston, "at_port", 32 * 24, 39)  # one long stay, to keep the test short
    _state(houston, "in_transit_laden", 39, None)
    _old_call(houston, 36 * 24, 39, "loading", (EMPTY, FULL))

    await CargoDetector().detect(datetime.now(timezone.utc) - timedelta(days=6))

    houston.execute("SELECT count(*) FROM port_calls")
    assert houston.fetchone() == (1,)


async def test_cargo_of_the_old_detector_is_not_lost_without_drafts(houston):
    _state(houston, "at_port", 100, 94)
    _state(houston, "out_of_range", 94, 41)
    _state(houston, "at_port", 41, 39)
    _state(houston, "in_transit_laden", 39, None)
    _old_call(houston, 100, 94, "loading", (None, None), _old_event(houston, 95))

    await late_call_drafts.correct_split_calls()

    houston.execute("SELECT count(*) FROM cargo_events")
    assert houston.fetchone() == (1,)


async def test_cargo_of_the_old_detector_is_not_counted_beside_the_new_one(houston):
    _draft(houston, 100, EMPTY)
    _draft(houston, 40, FULL)
    _state(houston, "at_port", 100, 94)
    _state(houston, "out_of_range", 94, 41)
    _state(houston, "at_port", 41, 39)
    _state(houston, "in_transit_laden", 39, None)
    _old_call(houston, 100, 94, "no_draft", (EMPTY, None))
    _old_event(houston, 60)  # fell in the silence

    await late_call_drafts.correct_split_calls()

    assert _stored(houston) == [("loading", EMPTY, FULL, "loading")]
    houston.execute("SELECT count(*) FROM cargo_events")
    assert houston.fetchone() == (1,)


async def test_the_correction_adds_no_calls_that_were_never_stored(houston):
    _state(houston, "at_port", 100, 94)
    _state(houston, "in_transit_laden", 94, None)
    _state(houston, "at_port", 60, 50)
    _old_call(houston, 100, 94)  # the later stay was never stored

    await late_call_drafts.correct_split_calls()

    houston.execute("SELECT count(*) FROM port_calls")
    assert houston.fetchone() == (1,)


def _count(db, table):
    db.execute(f"SELECT count(*) FROM {table}")
    return db.fetchone()[0]


async def test_two_detectors_at_once_store_one_cargo(houston, monkeypatch):
    """The one-time correction and the live detector run in the same worker: both may see the same grown call."""
    _draft(houston, 200, EMPTY)
    _state(houston, "at_port", 200, 194)
    _state(houston, "out_of_range", 194, None)
    await _detect()
    houston.execute("UPDATE vessel_state_history SET ended_at = now() - interval '105 hours' WHERE state = 'out_of_range'")
    _draft(houston, 104, FULL)
    _state(houston, "at_port", 105, 103)
    _state(houston, "in_transit_laden", 103, None)

    read_drafts = CargoDetector._call_drafts

    async def slow_drafts(self, *args):
        await asyncio.sleep(0.5)  # Both have read the stored calls before either writes
        return await read_drafts(self, *args)

    monkeypatch.setattr(CargoDetector, "_call_drafts", slow_drafts)
    results = await asyncio.gather(_detect(), _detect(), return_exceptions=True)

    assert [r for r in results if isinstance(r, Exception)] == []
    assert (_count(houston, "port_calls"), _count(houston, "cargo_events")) == (1, 1)


async def test_a_call_recorded_days_late_is_counted_on_its_stored_day(houston):
    """A call held while the ship was silent is recorded 4 days after it left: that day is stored already."""
    _draft(houston, 250, EMPTY)
    _draft(houston, 190, FULL)
    _state(houston, "at_port", 200, 194)
    _state(houston, "out_of_range", 194, None)
    day = "(now() - interval '194 hours') AT TIME ZONE 'UTC'"
    houston.execute(f"INSERT INTO oil_market_snapshots (snapshot_date, cargo_events_24h, estimated_volume_barrels_24h) VALUES (({day})::date, 0, 0)")
    houston.execute(  # An earlier event: the recount leaves the days up to the first event as they are
        f"INSERT INTO cargo_events (id, mmsi, port_id, event_type, created_at) VALUES (gen_random_uuid(), {SHIP}, 1, 'loading', now() - interval '30 days')"
    )

    await _detect()

    houston.execute(f"SELECT cargo_events_24h FROM oil_market_snapshots WHERE snapshot_date = ({day})::date")
    assert houston.fetchone() == (1,)
