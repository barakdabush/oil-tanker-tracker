"""A speed that cannot be true (AIS sends 102.3 for "not available") is unknown, and unknown is not stopped."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models import VesselPosition
from app.services import ais_ingestion, speed_cleanup
from app.services.digitraffic_ingestion import SOURCE as DIGITRAFFIC
from app.services.port_berthing_replay import classify_track
from app.services.vessel_state_classifier import classify_vessel_state_with_reason, compute_stationary_kinematics
from app.services.vessel_writer import _vessel_upsert
from app.utils.ais_coverage_grid import classify_silence
from app.utils.geo import known_speed
from tests.ais.test_ais_coverage_grid import GRID
from tests.ais.test_position_validation import _pos_msg, reset_ingestion_state  # noqa: F401  a fixture

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "sent, known",
    [(0, 0), (12.5, 12.5), (40, 40), (40.1, None), (102.2, None), (102.3, None), (-1, None), (None, None), (float("nan"), None)],
)
def test_known_speed(sent, known):
    assert known_speed(sent) == known


@pytest.mark.parametrize("source", ["aisstream", "openwaters:aishub", "openwaters:udp:1", DIGITRAFFIC, "barentswatch", "hormuz_now"])
@pytest.mark.parametrize("sent, known", [(102.3, None), (-0.5, None), (11.0, 11.0)])
async def test_every_feed_keeps_the_position_but_not_an_impossible_speed(reset_ingestion_state, source, sent, known):  # noqa: F811
    mmsi = 211000001
    ais_ingestion._known_tankers.add(mmsi)
    message = _pos_msg(mmsi, 25.5, 55.5, NOW.isoformat(), source=source)
    message["Message"]["PositionReport"] |= {"Sog": sent, "Cog": 90.0}
    await ais_ingestion._handle_position_report(message, "PositionReport")

    [stored] = ais_ingestion._position_batch
    assert (stored["latitude"], stored["longitude"], stored["speed"]) == (25.5, 55.5, known)
    ship = ais_ingestion._vessel_batch[mmsi]
    assert (ship["last_lat"], ship["last_speed"]) == (25.5, known)
    # The course of a ship is only its direction when it is known to move
    assert ship.get("last_heading") == (90 if known else None)
    [sent_to_map] = reset_ingestion_state
    assert (sent_to_map["lat"], sent_to_map["speed"]) == (25.5, known)


def test_a_new_position_without_speed_replaces_the_old_speed():
    row = {"mmsi": 1, "last_seen": NOW, "last_lat": 1.0, "last_lon": 1.0, "last_speed": None}
    sql = str(_vessel_upsert([row], set(row)).compile(dialect=postgresql.dialect()))
    # But a report without a position (name, size) leaves it alone
    assert "last_speed = CASE WHEN (excluded.last_lat IS NOT NULL) THEN excluded.last_speed ELSE vessels.last_speed END" in sql


def test_old_rows_are_read_without_an_impossible_speed():
    read = VesselPosition.speed.type.process_result_value
    assert (read(102.3, None), read(12.0, None), read(None, None)) == (None, 12.0, None)


def _state(speed=None, nav_status=None, kinematics=None, cargo_status="unknown", **place):
    place = {"nearest_port_id": 7, "nearest_port_dist_km": 3.0} | place
    return classify_vessel_state_with_reason(
        age_hours=0.1, speed=speed, nav_status=nav_status, cargo_status=cargo_status, is_dark=False,
        in_active_sts=False, kinematics=kinematics, **place,
    )


def _moves(step_deg):
    return compute_stationary_kinematics([(i * 1800.0, 25.0 + i * step_deg, 55.0, None) for i in range(6)])


def test_state_of_a_ship_without_speed():
    # Passing a port, or no sign of any kind
    assert _state(kinematics=_moves(0.05)) == ("in_transit_unknown", None, "speed_unknown")
    assert _state(kinematics=_moves(0.05), nav_status=5, cargo_status="laden")[0] == "in_transit_laden"
    assert _state() == ("in_transit_unknown", None, "speed_unknown")
    assert _state(nav_status=0, cargo_status="ballast")[0] == "in_transit_ballast"
    # Signs that it lies still: it did not move, says so, or is in a berth or anchorage
    assert _state(kinematics=_moves(0.0))[:2] == ("at_port", 7)
    assert _state(nav_status=5)[:2] == ("at_port", 7)
    assert _state(nav_status=1)[:2] == ("anchored_waiting", 7)
    assert _state(berth_zone_port_id=7)[:2] == ("at_port", 7)
    # A known speed is still believed
    assert _state(speed=0.0) == ("at_port", 7, "port_radius_stationary")


def test_silent_ship_without_speed_is_not_called_stopped():
    assert classify_silence(GRID, 52.0, 4.0, None, None, 30) == ("dark", "silent_motion_unknown")
    assert classify_silence(GRID, 52.0, 4.0, 0.0, None, 30) == ("dark", "silent_while_stationary")


@pytest.mark.parametrize("step_deg, in_port", [(0.0, True), (0.01, False)])
def test_replay_of_a_track_without_speed_looks_at_the_movement(step_deg, in_port):
    zones = SimpleNamespace(locate=lambda lat, lon: (None, None, 7, 2.0))
    rows = [
        SimpleNamespace(
            time=NOW + timedelta(minutes=30 * i), latitude=25.0 + i * step_deg, longitude=55.0, speed=None,
            nav_status=None, heading=None, course=None,
        )
        for i in range(6)
    ]
    assert (classify_track(rows, zones, False)[-1][2] == 7) is in_port


async def test_cleanup_reads_only_the_days_that_are_not_compressed(monkeypatch):
    periods = []

    async def clear(start, end):
        periods.append((start, end))
        return 2

    async def ships():
        return 3

    monkeypatch.setattr(speed_cleanup, "_clear_positions", clear)
    monkeypatch.setattr(speed_cleanup, "_clear_ships", ships)
    monkeypatch.setattr(speed_cleanup, "_PAUSE_S", 0)
    assert await speed_cleanup.clear_impossible_speeds(NOW) == (3, 24)
    assert periods[0][0] == NOW - timedelta(days=3) and periods[-1][1] == NOW
    assert all(end == start for (_, end), (start, _) in zip(periods, periods[1:]))
