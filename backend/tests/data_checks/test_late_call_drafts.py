"""Port calls whose new draft is reported days after sailing, on a real database."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services import cargo_detector, global_oil_feature_builder, late_call_drafts
from app.services.cargo_detector import CargoDetector

SHIP = 311000001


@pytest.fixture
def port_call(db, monkeypatch):
    """An empty Aframax that left Houston 4 days ago, and reported her new draft a day and a half after that."""
    monkeypatch.setattr(late_call_drafts, "_PAUSE_S", 0)
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    for module in (cargo_detector, late_call_drafts, global_oil_feature_builder):
        monkeypatch.setattr(module, "async_session", lambda: AsyncSession(engine, expire_on_commit=False))
    db.execute("INSERT INTO ports (id, name, country, latitude, longitude) VALUES (1, 'Houston', 'USA', 29.7, -95.2)")
    db.execute(f"INSERT INTO vessels (mmsi, length, beam, dwt, dwt_source, last_seen) VALUES ({SHIP}, 250, 44, 115000, 'registry', now()), (311000002, 250, 44, 115000, 'registry', now())")
    db.execute(f"""
        INSERT INTO vessel_state_history (id, mmsi, state, port_id, started_at, ended_at) VALUES
        (gen_random_uuid(), {SHIP}, 'at_port', 1, now() - interval '5 days', now() - interval '4 days'),
        (gen_random_uuid(), {SHIP}, 'in_transit_laden', NULL, now() - interval '4 days', NULL)
    """)
    for hours, draft in ((126, 8.5), (95, 8.5), (60, 13.7)):
        db.execute(f"INSERT INTO vessel_positions (time, mmsi, latitude, longitude, draft) VALUES (now() - interval '{hours} hours', {SHIP}, 29, -94, {draft})")
    return db


def _stored(db):
    db.execute("SELECT p.outcome, p.draft_out, e.event_type, e.created_at = p.departure_time FROM port_calls p LEFT JOIN cargo_events e ON e.id = p.cargo_event_id")
    return db.fetchall()


async def _detect():
    await CargoDetector().detect(datetime.now(timezone.utc) - timedelta(days=10))


async def test_a_loading_reported_late_is_found_afterwards_and_only_once(port_call):
    port_call.execute("UPDATE vessel_positions SET draft = 8.5 WHERE draft = 13.7")  # not reported yet
    await _detect()
    assert _stored(port_call) == [("no_change", 8.5, None, None)]

    port_call.execute("UPDATE vessel_positions SET draft = 13.7 WHERE time > now() - interval '61 hours'")
    assert await late_call_drafts.look_again() == 1
    assert await late_call_drafts.look_again() == 0
    await _detect()
    assert _stored(port_call) == [("loading", 13.7, "loading", True)]


async def test_a_draft_after_a_meeting_with_another_ship_does_not_belong_to_the_port(port_call):
    port_call.execute(f"""
        INSERT INTO sts_events (id, vessel_a_mmsi, vessel_b_mmsi, start_time, status)
        VALUES (gen_random_uuid(), 311000002, {SHIP}, now() - interval '70 hours', 'detected')
    """)
    await _detect()

    assert _stored(port_call) == [("no_change", 8.5, None, None)]


async def test_history_is_corrected_once_and_the_old_barrels_are_kept(port_call):
    port_call.execute("INSERT INTO data_repairs (name, part, rows_changed) VALUES ('drafts_divided_by_10', 'finished', 1)")
    port_call.execute(f"INSERT INTO cargo_events (id, mmsi, port_id, event_type, draft_arrival, draft_departure, estimated_volume_barrels, created_at) VALUES (gen_random_uuid(), {SHIP}, 1, 'loading', 8.5, 13.7, 364000, now())")

    assert await late_call_drafts.correct_history()
    assert await late_call_drafts.correct_history()

    port_call.execute("SELECT e.estimated_volume_barrels, u.old_values ->> 'estimated_volume_barrels' FROM cargo_events e JOIN data_repair_undo u ON u.row_key = e.id::text")
    (barrels, old), = port_call.fetchall()
    assert barrels > 600_000 and float(old) == 364_000


async def test_history_waits_for_the_repair_of_the_drafts(port_call):
    assert not await late_call_drafts.correct_history()
