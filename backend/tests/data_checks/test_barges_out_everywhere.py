"""One tanker and one river barge do the same things. Every number about them must be about the tanker alone."""

from datetime import datetime, timezone

import pytest

from app.api.agent_intel import get_agent_intel_context
from app.api.alerts import get_chokepoint_transits
from app.api.analytics import (
    get_dashboard, get_fleet_status, get_oil_flow, get_oil_flow_pulse, get_top_routes, get_volume_over_time,
)
from app.api.ports import get_port_activity, get_port_volumes
from app.api.schedules import get_delayed_ports, get_global_schedule_summary
from app.models import OilOnWaterSnapshot
from app.services import global_oil_feature_builder as builder
from app.services.chokepoint_traffic import _load_usual_silence
from app.services.oil_on_water_estimator import OilOnWaterEstimator
from app.services.traffic_lanes import LaneParams, compute_traffic_lanes
from tests.data_checks.cases import ship

TANKER, BARGE = 311000001, 244000001
PORT = 1


@pytest.fixture
def both(db):
    db.execute(
        "INSERT INTO ports (id, name, latitude, longitude, region) VALUES (1, 'Rotterdam', 51.9, 4.2, 'Europe'), "
        "(2, 'Antwerp', 51.3, 4.3, 'Europe')"
    )
    db.execute(
        "INSERT INTO unlocode_ports (locode, name, normalized_name, country_code, region, latitude, longitude, is_anchorage) "
        "VALUES ('NLRTM', 'Rotterdam', 'ROTTERDAM', 'NL', 'Europe', 51.9, 4.5, false)"
    )
    sailing = {"cargo_status": "'laden'", "operational_state": "'in_transit_laden'", "last_speed": 9}
    db.execute(ship(TANKER, **sailing, dwt=100_000, dwt_source="'registry'"))
    db.execute(ship(BARGE, **sailing, length=135, beam=14, dwt=9000))  # The weight is our own estimate
    for mmsi in (TANKER, BARGE):
        for days_ago in (0, 2):
            db.execute(
                "INSERT INTO cargo_events (id, mmsi, port_id, event_type, estimated_volume_barrels, created_at, departure_time) "
                "VALUES (gen_random_uuid(), %s, 1, 'loading', 1000000, now() - %s * interval '1 day', now() - %s * interval '1 day')",
                (mmsi, days_ago, days_ago),
            )
        db.execute(
            "INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, outcome) "
            "VALUES (gen_random_uuid(), %s, 1, now() - interval '1 day', now() - interval '1 day', now(), 'loading')", (mmsi,)
        )
        db.execute(
            "INSERT INTO voyage_legs (id, mmsi, origin_port_id, destination_port_id, departure_time, estimated_volume_barrels) "
            "VALUES (gen_random_uuid(), %s, 1, 2, now(), 1000)", (mmsi,)
        )
        db.execute(
            "INSERT INTO vessel_schedules (mmsi, resolved_locode, schedule_status, delay_hours, evaluated_at) "
            "VALUES (%s, 'NLRTM', 'delayed', 10, now())", (mmsi,)
        )
    return db


async def test_cargo_of_a_port(both, session):
    events = await get_port_activity(PORT, days=7, db=session)
    assert {event.mmsi for event in events} == {TANKER} and len(events) == 2
    summary = (await get_port_volumes(PORT, days=30, db=session))["summary"]
    assert (summary["loaded_bbl"], summary["loading_events"], summary["calls_seen"]) == (2_000_000, 2, 2)


async def test_dashboard_and_the_ai_briefing_name_the_same_numbers(both, session):
    dashboard = await get_dashboard(db=session)
    briefing = (await get_agent_intel_context(days=3, top_events=1, db=session)).analytics
    assert dashboard.fleet == await get_fleet_status(db=session)
    assert (dashboard.fleet.total_vessels, dashboard.fleet.in_transit, dashboard.fleet.loaded) == (1, 1, 1)
    assert [event.mmsi for event in dashboard.recent_cargo_events] == [TANKER]
    assert (briefing.total_vessels, briefing.in_transit, briefing.at_port) == (1, 1, 0)
    assert (briefing.cargo_events_24h, briefing.daily_volume_barrels) == (1, 1_000_000) == (1, dashboard.daily_volume_barrels)
    assert briefing.ongoing_sts == dashboard.ongoing_sts_events


async def test_sts_counts_need_two_shown_ships(both, session):
    both.execute(ship(TANKER + 1))
    for other in (TANKER + 1, BARGE):
        both.execute(
            "INSERT INTO sts_open_meetings (vessel_a_mmsi, vessel_b_mmsi, started_at, last_together_at) "
            f"VALUES ({TANKER}, {other}, now() - interval '3 hours', now())"
        )
    assert (await get_dashboard(db=session)).ongoing_sts_events == 1
    assert (await get_agent_intel_context(days=3, top_events=1, db=session)).analytics.ongoing_sts == 1


async def test_a_ship_that_is_surely_no_tanker_is_hidden_like_a_barge(both, session):
    both.execute(ship(TANKER + 1, last_speed=9, is_other_ship="true"))
    both.execute(ship(TANKER + 2, last_speed=9, is_other_ship="false"))
    assert (await get_dashboard(db=session)).fleet.total_vessels == 2


async def test_cargo_charts(both, session):
    assert [(flow.volume_barrels, flow.vessel_count) for flow in await get_oil_flow(days=30, db=session)] == [(2_000_000, 2)]
    assert [day.volume_barrels for day in await get_volume_over_time(days=30, db=session)] == [1_000_000, 1_000_000]
    assert [route.voyage_count for route in await get_top_routes(limit=5, db=session)] == [1]


async def test_oil_flow_chart(both, session):
    now = datetime.now(timezone.utc)
    oil = await OilOnWaterEstimator().compute(session, now)
    session.add(
        OilOnWaterSnapshot(
            time=now, total_bbl=oil.total_bbl, low_bbl=oil.low_bbl, high_bbl=oil.high_bbl,
            ships_counted=oil.ships_counted, ships_live=oil.ships_live, ships_carried=oil.ships_carried,
            ships_expired=oil.ships_expired, untracked_extrapolated_bbl=oil.untracked_extrapolated_bbl,
            detail=oil.as_dict(),
        )
    )
    await session.flush()
    pulse = await get_oil_flow_pulse(days=7, chokepoint_id=None, db=session)
    assert pulse["headline"]["in_transit_laden_vessels"] == 1
    assert sum(day["cargo_events_mbbl"] for day in pulse["daily_series"]) == 2


async def test_ships_that_passed_a_strait(both, session):
    both.execute(
        "INSERT INTO chokepoints (id, name, passage_line, inward_label, outward_label) "
        "VALUES (1, 'Dover Strait', ST_GeomFromText('LINESTRING(1.30 51.17, 1.66 50.84)', 4326), 'in', 'out')"
    )
    both.execute(
        "INSERT INTO chokepoint_passages (chokepoint_id, mmsi, passed_at, inward, silence_hours, cargo_status) "
        f"VALUES (1, {TANKER}, now(), true, 1, 'laden'), (1, {BARGE}, now(), true, 9, 'laden')"
    )
    # A strait has a number only when ships are heard there and the recount of the past got that far
    both.execute(
        "INSERT INTO chokepoint_hearing_daily (chokepoint_id, day, tankers_heard) "
        "SELECT 1, (now() AT TIME ZONE 'UTC')::date - n, 50 FROM generate_series(0, 9) AS n"
    )
    both.execute(
        "INSERT INTO data_repairs (name, part, rows_changed) "
        "VALUES ('chokepoint_passages', ((now() AT TIME ZONE 'UTC')::date - 60)::text, 0)"
    )
    assert [passage.mmsi for passage in await get_chokepoint_transits(1, hours=24, limit=10, db=session)] == [TANKER]
    assert await _load_usual_silence(session, datetime.now(timezone.utc).date()) == {1: 1}
    assert (await get_agent_intel_context(days=3, top_events=1, db=session)).analytics.chokepoint_transits_24h == {"Dover Strait": 1}


async def test_schedules_of_a_ship_that_is_hidden_now(both, session):
    summary = await get_global_schedule_summary(hours=24, cargo_status=None, db=session)
    assert (summary.total_active_vessels, summary.delayed_count) == (1, 1)
    assert [port.inbound_vessels for port in await get_delayed_ports(limit=10, region=None, hours=24, db=session)] == [1]


async def test_traffic_lanes(both, session):
    for mmsi, lat in ((TANKER, 40), (BARGE, 50)):
        for hour in range(3):
            both.execute(
                "INSERT INTO vessel_positions (time, mmsi, latitude, longitude, speed) "
                f"VALUES (now() - interval '{hour} hours', {mmsi}, {lat}, {5 + 0.1 * hour}, 9)"
            )
    lanes = await compute_traffic_lanes(session, LaneParams(min_vessels=1))
    assert lanes["cells"] and {round(cell["lat"]) for cell in lanes["cells"]} == {40}


async def test_cargo_of_past_days_is_counted_again(both, session, monkeypatch):
    """Days before the first stored event keep what they had."""
    both.execute(ship(TANKER + 2))
    both.execute(
        "INSERT INTO cargo_events (id, mmsi, port_id, event_type, estimated_volume_barrels, created_at) "
        f"VALUES (gen_random_uuid(), {TANKER + 2}, 1, 'loading', 5, now() - interval '3 days')"
    )
    for days_ago in (1, 2, 5):
        both.execute(
            "INSERT INTO oil_market_snapshots (snapshot_date, cargo_events_24h, estimated_volume_barrels_24h, anchored_waiting_count) "
            f"VALUES ((now() AT TIME ZONE 'UTC')::date - {days_ago}, 9, 9000, 7)"
        )

    class SameSession:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr(builder, "async_session", SameSession)
    assert await builder.GlobalOilFeatureBuilder().recompute_cargo_history() == 2
    both.execute(
        "SELECT cargo_events_24h, estimated_volume_barrels_24h, anchored_waiting_count FROM oil_market_snapshots ORDER BY snapshot_date"
    )
    assert both.fetchall() == [(9, 9000, 7), (1, 1_000_000, 7), (0, 0, 7)]
    assert await builder.GlobalOilFeatureBuilder().recompute_cargo_history() == 0
