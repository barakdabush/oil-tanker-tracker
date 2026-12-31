"""Worldwide AIS coverage switch and its load guard."""

import pytest

from app.services.ais_coverage import WORLD_BBOX, AISCoverageController

ZONES = [(0.0, 0.0, 1.0, 1.0), (2.0, 2.0, 3.0, 3.0)]


def _ok(c, t, msgs=0, tankers=0):
    return c.sample(t, msgs, tankers, rss_mb=300, host_available_mb=800, loop_lag_ms=5)


def test_zones_mode_never_goes_global():
    c = AISCoverageController(mode="zones")
    assert c.subscription_boxes(ZONES) == ZONES
    assert c.sample(0, 0, 0, rss_mb=5000, host_available_mb=0, loop_lag_ms=99999) is None
    assert c.stats()["ais_global_active"] == 0


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        AISCoverageController(mode="world")


def test_trial_reverts_after_its_duration_and_keeps_the_numbers():
    c = AISCoverageController(mode="global_trial", trial_minutes=1)
    assert c.subscription_boxes(ZONES) == [WORLD_BBOX]
    assert _ok(c, 0, 0, 0) is None
    assert _ok(c, 30, 3000, 300) is None  # 6000 msg/min, 600 tankers/min
    assert _ok(c, 60, 9000, 600) == "trial_complete"  # 12000 msg/min
    assert c.subscription_boxes(ZONES) == ZONES
    s = c.stats()
    assert s["ais_global_active"] == 0 and s["ais_global_revert_code"] == 1
    assert s["global_minutes_run"] == 1
    assert s["global_avg_msgs_per_min"] == 9000
    assert s["global_avg_tanker_positions_per_min"] == 600
    assert s["global_peak_msgs_per_min"] == 12000
    # Back on zones: later samples no longer count toward the global window.
    _ok(c, 90, 9100, 610)
    assert c.stats()["global_avg_msgs_per_min"] == 9000
    assert c.stats()["aisstream_msgs_per_min"] == 200


@pytest.mark.parametrize(
    "kwargs, reason, code",
    [
        (dict(rss_mb=1500, host_available_mb=800, loop_lag_ms=5), "process_memory", 2),
        (dict(rss_mb=300, host_available_mb=100, loop_lag_ms=5), "host_memory", 3),
        (dict(rss_mb=300, host_available_mb=800, loop_lag_ms=5000), "loop_lag", 4),
    ],
)
def test_guard_reverts_only_after_consecutive_breaches(kwargs, reason, code):
    c = AISCoverageController(mode="global", max_rss_mb=1000, min_host_available_mb=250, max_loop_lag_ms=2000)
    assert c.sample(0, 0, 0, **kwargs) is None
    assert c.sample(10, 0, 0, **kwargs) is None
    _ok(c, 20)  # a healthy sample resets the streak
    assert c.sample(30, 0, 0, **kwargs) is None
    assert c.sample(40, 0, 0, **kwargs) is None
    assert c.sample(50, 0, 0, **kwargs) == reason
    assert not c.global_active
    assert c.stats()["ais_global_revert_code"] == code


def test_plain_global_mode_has_no_time_limit():
    c = AISCoverageController(mode="global", trial_minutes=1)
    for t in range(0, 7200, 10):
        assert _ok(c, t) is None
    assert c.global_active


def test_unknown_host_memory_does_not_trip_the_guard():
    c = AISCoverageController(mode="global", min_host_available_mb=250)
    for t in range(0, 100, 10):
        assert c.sample(t, 0, 0, rss_mb=300, host_available_mb=-1, loop_lag_ms=5) is None
    assert c.global_active


@pytest.mark.asyncio
async def test_monitor_closes_socket_on_revert_and_resubscribes_to_zones(monkeypatch):
    import asyncio

    from app.services import ais_ingestion as ing

    class FakeWS:
        closed = False

        async def close(self):
            self.closed = True

    ws = FakeWS()
    ctrl = AISCoverageController(mode="global_trial", trial_minutes=0)
    monkeypatch.setattr(ing.settings, "AISSTREAM_ENABLED", True)
    monkeypatch.setattr(ing, "_coverage", ctrl)
    monkeypatch.setattr(ing, "_aisstream_ws", ws)
    monkeypatch.setattr(ing, "COVERAGE_SAMPLE_SECONDS", 0.0)

    assert ctrl.subscription_boxes(ing.AISSTREAM_BBOXES) == [WORLD_BBOX]
    await ing._coverage_monitor_tick(asyncio.get_event_loop())
    assert ws.closed
    assert ctrl.subscription_boxes(ing.AISSTREAM_BBOXES) == list(ing.AISSTREAM_BBOXES)
    assert ing.get_ingestion_stats()["ais_global_revert_code"] == 1
