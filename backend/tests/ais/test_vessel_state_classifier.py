"""Unit tests for VesselStateClassifier pure state & cargo classification."""

import pytest

from app.services.vessel_state_classifier import (
    classify_vessel_state,
    determine_cargo_status,
)


def test_determine_cargo_status_from_draft_bounds():
    assert determine_cargo_status(16.0, 9.0, 17.0) == "laden"
    assert determine_cargo_status(9.5, 9.0, 17.0) == "ballast"
    # Narrow draft range falls back to latest cargo event
    assert determine_cargo_status(10.0, 10.0, 10.3, "loading") == "laden"
    assert determine_cargo_status(10.0, 10.0, 10.3, "unloading") == "ballast"
    assert determine_cargo_status(None, None, None) == "unknown"


def test_classify_vessel_state_priority_order():
    # 1. Dark overrides everything
    state, port_id = classify_vessel_state(
        age_hours=7.0,
        speed=12.0,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=True,
        nearest_port_id=1,
        nearest_port_dist_km=2.0,
    )
    assert state == "dark" and port_id is None

    # 2. STS transfer overrides port/transit when not dark
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.5,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=True,
        nearest_port_id=1,
        nearest_port_dist_km=30.0,
    )
    assert state == "sts_transfer" and port_id is None

    # 3. At port (berthed <= 5km and moored or <= 0.5 kn)
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.2,
        nav_status=5,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=42,
        nearest_port_dist_km=3.0,
    )
    assert state == "at_port" and port_id == 42

    # 4. Anchored waiting outside port (5-25km, <= 1.5 kn)
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.8,
        nav_status=1,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=42,
        nearest_port_dist_km=12.0,
    )
    assert state == "anchored_waiting" and port_id == 42

    # 5. Floating storage (laden, stationary offshore >= 7 days)
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.3,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=42,
        nearest_port_dist_km=80.0,
        stationary_days=8.0,
    )
    assert state == "floating_storage" and port_id is None

    # 6. In transit laden
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=13.5,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
    )
    assert state == "in_transit_laden" and port_id is None

    # 7. In transit ballast
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=14.0,
        nav_status=0,
        cargo_status="ballast",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
    )
    assert state == "in_transit_ballast" and port_id is None

    # 7b. In transit unknown (must NOT be misclassified as ballast)
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=14.0,
        nav_status=0,
        cargo_status="unknown",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
    )
    assert state == "in_transit_unknown" and port_id is None

    # 8. Idle / drifting offshore < 7 days
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.5,
        nav_status=0,
        cargo_status="ballast",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
        stationary_days=2.0,
    )
    assert state == "idle_drifting" and port_id is None


def test_classify_vessel_state_polygon_zones_and_small_craft():
    # Inside PostGIS berth polygon (e.g. Maasvlakte >5km from Rotterdam center) -> at_port
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.1,
        nav_status=5,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
        berth_zone_port_id=25,
    )
    assert state == "at_port" and port_id == 25

    # Inside PostGIS anchorage polygon -> anchored_waiting
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.3,
        nav_status=1,
        cargo_status="unknown",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
        anchorage_zone_port_id=46,
    )
    assert state == "anchored_waiting" and port_id == 46

    # Small harbor barge (<60m) inside anchorage polygon -> excluded from port queue (idle_drifting)
    state, port_id = classify_vessel_state(
        age_hours=0.1,
        speed=0.0,
        nav_status=1,
        cargo_status="unknown",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=None,
        nearest_port_dist_km=None,
        anchorage_zone_port_id=46,
        is_small_craft=True,
    )
    assert state == "idle_drifting" and port_id is None


async def test_classify_all_active_sts_uses_vessel_a_and_b_mmsi(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.services import vessel_state_classifier as vsc

    now = datetime.now(timezone.utc)
    vessel = SimpleNamespace(
        mmsi=111222333,
        last_seen=now,
        last_lat=25.0,
        last_lon=55.0,
        last_speed=0.4,
        draft=14.0,
        min_draft=9.0,
        max_draft=15.0,
        cargo_status=None,
        operational_state=None,
        state_since=None,
        current_port_id=None,
    )

    def make_result(rows):
        res = MagicMock()
        res.all.return_value = rows
        res.scalars.return_value.all.return_value = rows
        return res

    # Sequence of execute() calls in classify_all():
    # 1. ports, 2. vessels, 3. dark_mmsis, 4. sts_rows, 5. nav_rows, 6. cargo_rows, 7. open_rows, 7b. kin_rows, 7c. named ports
    execute_results = [
        make_result([]),
        make_result([vessel]),
        make_result([]),
        make_result([SimpleNamespace(vessel_a_mmsi=111222333, vessel_b_mmsi=444555666)]),
        make_result([]),
        make_result([]),
        make_result([]),
        make_result([]),
        make_result([]),
    ]

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute_results)
    session.add = MagicMock()
    session.commit = AsyncMock()

    session_ctx = MagicMock()
    session_ctx.__aenter__ = AsyncMock(return_value=session)
    session_ctx.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(vsc, "async_session", lambda: session_ctx)

    result = await vsc.VesselStateClassifier().classify_all()

    assert result == {"classified": 1, "transitions": 1}
    assert vessel.operational_state == "sts_transfer"
    assert vessel.state_reason == "active_sts_encounter"
    assert vessel.current_port_id is None
    session.add.assert_called_once()
    session.commit.assert_awaited_once()


@pytest.mark.parametrize("hours, reason, state", [(9, "changed_mmsi", "out_of_range"), (9, None, "dark"), (0, "changed_mmsi", "in_transit_laden")])
async def test_record_of_a_ship_with_a_new_mmsi_is_not_dark(monkeypatch, hours, reason, state):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    import app.services.vessel_state_classifier as vsc

    vessel = SimpleNamespace(
        mmsi=1, last_lat=26.2, last_lon=56.4, last_speed=11.0, draft=14.0, min_draft=9.0, max_draft=15.0,
        last_seen=datetime.now(timezone.utc) - timedelta(hours=hours), cargo_status=None, operational_state=None,
        state_reason=reason, state_since=None, current_port_id=None,
    )

    def rows(value):
        return MagicMock(all=MagicMock(return_value=value), scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=value))))

    session = MagicMock(execute=AsyncMock(side_effect=[rows([]), rows([vessel]), *(rows([]) for _ in range(9))]), commit=AsyncMock())
    context = MagicMock(__aenter__=AsyncMock(return_value=session), __aexit__=AsyncMock(return_value=False))
    monkeypatch.setattr(vsc, "async_session", lambda: context)
    await vsc.VesselStateClassifier().classify_all()
    assert vessel.operational_state == state
    assert (vessel.state_reason == "changed_mmsi") == (state == "out_of_range")


async def test_classify_all_ignores_stale_dark_gap_for_fresh_vessel(monkeypatch):
    """A vessel seen 1 minute ago must not stay 'dark' while awaiting DarkFleetDetector resolution."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    import app.services.vessel_state_classifier as vsc

    now = datetime.now(timezone.utc)
    vessel = SimpleNamespace(
        mmsi=987654321,
        last_lat=26.2,
        last_lon=56.4,
        last_speed=11.0,
        last_seen=now - timedelta(minutes=1),
        draft=14.0,
        min_draft=9.0,
        max_draft=15.0,
        cargo_status=None,
        operational_state="dark",
        state_since=now - timedelta(hours=8),
        current_port_id=None,
    )

    def make_result(rows):
        res = MagicMock()
        res.all.return_value = rows
        res.scalars.return_value.all.return_value = rows
        return res

    # Vessel still appears in dark_mmsis (unresolved AISGap), but last_seen is 1m ago
    execute_results = [
        make_result([]),
        make_result([vessel]),
        make_result([SimpleNamespace(mmsi=987654321, status="dark")]),
        make_result([]),
        make_result([]),
        make_result([]),
        make_result([]),
        make_result([]),
    ]

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute_results)
    session.add = MagicMock()
    session.commit = AsyncMock()

    session_ctx = MagicMock()
    session_ctx.__aenter__ = AsyncMock(return_value=session)
    session_ctx.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(vsc, "async_session", lambda: session_ctx)

    result = await vsc.VesselStateClassifier().classify_all()

    assert result == {"classified": 1, "transitions": 1}
    assert vessel.operational_state == "in_transit_laden"
    assert vessel.state_reason == "underway_laden"


def test_stationary_kinematics_distinguishes_locked_berth_from_anchor_swing():
    from app.services.vessel_state_classifier import (
        classify_vessel_state_with_reason,
        compute_stationary_kinematics,
    )

    t0 = 1_796_700_000.0
    # 1. Locked at jetty for 1.5h: <15m drift, heading crossing 358°..2° (4° circular spread)
    locked_samples = [
        (t0, 25.12000, 56.35000, 358.0),
        (t0 + 1800, 25.12005, 56.35004, 0.0),
        (t0 + 3600, 25.12002, 56.35001, 2.0),
        (t0 + 5400, 25.12004, 56.35003, 359.0),
    ]
    locked = compute_stationary_kinematics(locked_samples)
    assert locked is not None
    assert locked.is_locked_berth is True
    assert locked.is_anchor_swing is False
    assert locked.heading_spread_deg is not None and locked.heading_spread_deg <= 5.0

    # 2. Swinging on anchor chain for 1.5h: ~160m drift & 90° heading swing
    swing_samples = [
        (t0, 25.12000, 56.35000, 40.0),
        (t0 + 1800, 25.12140, 56.35060, 85.0),
        (t0 + 3600, 25.11900, 56.35140, 130.0),
        (t0 + 5400, 25.12050, 56.34900, 75.0),
    ]
    swing = compute_stationary_kinematics(swing_samples)
    assert swing is not None
    assert swing.is_anchor_swing is True
    assert swing.is_locked_berth is False

    # Swinging ship within 5km port radius (no polygon, nav_status=0) -> anchored_waiting (not at_port!)
    state, port_id, reason = classify_vessel_state_with_reason(
        age_hours=0.1,
        speed=0.2,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=10,
        nearest_port_dist_km=3.2,
        kinematics=swing,
    )
    assert (state, port_id, reason) == ("anchored_waiting", 10, "kinematic_anchor_swing")

    # Locked ship at 6.5km terminal jetty (outside 5km radius, no polygon) -> promoted to at_port!
    state, port_id, reason = classify_vessel_state_with_reason(
        age_hours=0.1,
        speed=0.0,
        nav_status=0,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=10,
        nearest_port_dist_km=6.5,
        kinematics=locked,
    )
    assert (state, port_id, reason) == ("at_port", 10, "kinematic_locked_berth")

    # Anomaly: AIS broadcasts Moored (5) while swinging on anchor chain
    state, port_id, reason = classify_vessel_state_with_reason(
        age_hours=0.1,
        speed=0.1,
        nav_status=5,
        cargo_status="laden",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=10,
        nearest_port_dist_km=2.0,
        kinematics=swing,
    )
    assert (state, port_id, reason) == ("at_port", 10, "nav_moored_swing_anomaly")

    # Anomaly: AIS broadcasts At Anchor (1) while locked tight at a jetty
    state, port_id, reason = classify_vessel_state_with_reason(
        age_hours=0.1,
        speed=0.0,
        nav_status=1,
        cargo_status="ballast",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=10,
        nearest_port_dist_km=2.0,
        kinematics=locked,
    )
    assert (state, port_id, reason) == ("anchored_waiting", 10, "nav_anchored_locked_anomaly")



