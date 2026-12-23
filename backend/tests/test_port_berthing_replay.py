"""Replaying finished port waits from stored positions (days before the state interval log)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.port_berthing_replay import classify_track, intervals_from_track, replay_vessel_berthings
from app.services.port_stats_backfill import ZoneIndex
from app.utils.port_calls import StateInterval

T0 = datetime(2026, 5, 1, tzinfo=timezone.utc)
PORT = 7
PORT_LAT, PORT_LON = 25.0, 56.0
ZONES = ZoneIndex(radius_ports=[(PORT, PORT_LAT, PORT_LON)])


def pos(minutes, lat, lon, speed, nav_status=None, heading=None):
    return SimpleNamespace(
        time=T0 + timedelta(minutes=minutes),
        latitude=lat,
        longitude=lon,
        speed=speed,
        nav_status=nav_status,
        heading=heading,
        course=None,
    )


def every(start_h, end_h, step_min=10, **kw):
    return [pos(m, **kw) for m in range(int(start_h * 60), int(end_h * 60), step_min)]


SEA = dict(lat=24.0, lon=55.0, speed=12.0, nav_status=0)
ANCHORAGE = dict(lat=PORT_LAT + 0.03, lon=PORT_LON, speed=0.1, nav_status=1)  # ~3 km off, "at anchor"
BERTH = dict(lat=PORT_LAT, lon=PORT_LON, speed=0.0, nav_status=5)  # moored


def test_sea_then_anchorage_then_berth_gives_one_wait():
    track = every(-3, 0, **SEA) + every(0, 10, **ANCHORAGE) + every(10, 30, **BERTH) + every(30, 33, **SEA)
    [b] = replay_vessel_berthings(track, ZONES, small_craft=False)
    assert b.port_id == PORT
    assert b.arrival_known
    assert b.wait_hours == 10.0


def test_positions_are_sampled_once_per_classifier_slot():
    track = [pos(0, **SEA), pos(1, **SEA), pos(4, **SEA), pos(6, **SEA)]
    samples = classify_track(track, ZONES, small_craft=False)
    assert [s[0] for s in samples] == [T0 + timedelta(minutes=4), T0 + timedelta(minutes=6)]


def test_silence_over_six_hours_becomes_dark_after_the_last_state_is_held():
    samples = [
        (T0, "anchored_waiting", PORT),
        (T0 + timedelta(hours=1), "anchored_waiting", PORT),
        (T0 + timedelta(hours=10), "at_port", PORT),
    ]
    assert intervals_from_track(samples) == [
        StateInterval("anchored_waiting", PORT, T0, T0 + timedelta(hours=7)),
        StateInterval("dark", None, T0 + timedelta(hours=7), T0 + timedelta(hours=10)),
        StateInterval("at_port", PORT, T0 + timedelta(hours=10), None),
    ]


def test_long_silence_at_anchor_makes_the_arrival_unknown():
    track = (
        every(-3, 0, **SEA)
        + every(0, 2, **ANCHORAGE)
        + every(14, 20, **ANCHORAGE)  # silent 2h -> 14h: dark for 6h, longer than a short break
        + every(20, 30, **BERTH)
    )
    [b] = replay_vessel_berthings(track, ZONES, small_craft=False)
    assert not b.arrival_known
    assert b.wait_hours == 6.0


def test_ship_that_only_passes_by_has_no_berthing():
    assert replay_vessel_berthings(every(0, 10, **SEA), ZONES, small_craft=False) == []
