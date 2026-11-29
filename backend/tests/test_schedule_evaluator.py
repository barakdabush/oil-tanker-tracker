"""Unit tests for AIS ETA rollover parsing, searoute maritime routing, and schedule evaluation."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.ais_ingestion import parse_ais_eta
from app.services.destination_resolver import get_destination_resolver
from app.services.schedule_evaluator import (
    classify_schedule_status,
    estimate_speed_knots,
    evaluate_vessel_schedule,
)
from app.services.sea_router import compute_sea_route


def test_parse_ais_eta_closest_year_rollover():
    # Nov 29, 2026: Oct 27 should resolve to Oct 27, 2026 (NOT 2027!)
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    dt = parse_ais_eta({"Month": 10, "Day": 27, "Hour": 19, "Minute": 0}, now=now)
    assert dt == datetime(2026, 10, 27, 19, 0, tzinfo=timezone.utc)

    # Dec 28, 2026: Jan 3 should resolve to Jan 3, 2027
    dec_now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    jan_dt = parse_ais_eta({"Month": 1, "Day": 3, "Hour": 8, "Minute": 30}, now=dec_now)
    assert jan_dt == datetime(2027, 1, 3, 8, 30, tzinfo=timezone.utc)

    # AIS sentinel values: Hour=24 -> 0, Minute=60 -> 0; Month=0 -> None
    assert parse_ais_eta({"Month": 0, "Day": 0, "Hour": 24, "Minute": 60}, now=now) is None
    sentinel_dt = parse_ais_eta({"Month": 12, "Day": 2, "Hour": 24, "Minute": 60}, now=now)
    assert sentinel_dt == datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)


def test_searoute_avoids_land_baltic_to_antwerp():
    # Baltic Sea (55.31, 14.41) -> Antwerp (51.26, 4.40)
    # Straight-line haversine is ~410 nm across Denmark; real sea route around Skagerrak is ~700-800 nm
    route = compute_sea_route(55.31, 14.41, 51.26, 4.40)
    assert route.route_type == "searoute"
    assert 600 <= route.distance_nm <= 900
    assert len(route.coordinates_latlon) >= 4
    # First point is origin, last point is destination
    assert abs(route.coordinates_latlon[0][0] - 55.31) < 0.01
    assert abs(route.coordinates_latlon[-1][0] - 51.26) < 0.01


def test_estimate_speed_knots():
    assert estimate_speed_knots(None) == 12.0
    assert estimate_speed_knots(1.5) == 12.0  # slow/drifting uses cruising prior
    assert 12.0 < estimate_speed_knots(14.0) < 14.0
    assert estimate_speed_knots(25.0) == 18.0  # clamped


def test_evaluate_vessel_schedule_on_time_and_delayed():
    resolver = get_destination_resolver()
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)

    # English Channel -> Antwerp (~150-200 nm), speed 12.6 kn -> ~12-16h transit
    vessel_on_time = SimpleNamespace(
        mmsi=636023992,
        name="LAGERI",
        destination="BEANR",
        eta=now + timedelta(hours=18),
        last_lat=50.81,
        last_lon=1.44,
        last_speed=12.6,
        operational_state="in_transit_ballast",
    )
    ev1 = evaluate_vessel_schedule(vessel=vessel_on_time, existing=None, resolver=resolver, now=now)
    assert ev1.resolved_locode == "BEANR"
    assert ev1.schedule_status == "on_time"
    assert ev1.route_geojson is not None and len(ev1.route_geojson) >= 2

    # Same vessel, but reported ETA was 30h ago -> overdue
    vessel_overdue = SimpleNamespace(
        mmsi=636023993,
        name="LATE TANKER",
        destination="BEANR",
        eta=now - timedelta(hours=30),
        last_lat=50.81,
        last_lon=1.44,
        last_speed=10.0,
        operational_state="in_transit_laden",
    )
    ev2 = evaluate_vessel_schedule(vessel=vessel_overdue, existing=None, resolver=resolver, now=now)
    assert ev2.schedule_status == "overdue"
    assert ev2.delay_hours is not None and ev2.delay_hours >= 30.0

    # Vessel in Singapore heading to Oman with ETA 10 days ago -> stale_eta
    vessel_stale = SimpleNamespace(
        mmsi=431756000,
        name="HORAISAN",
        destination="OM MAF",
        eta=now - timedelta(days=10),
        last_lat=1.26,
        last_lon=104.01,
        last_speed=11.0,
        operational_state="in_transit_ballast",
    )
    ev3 = evaluate_vessel_schedule(vessel=vessel_stale, existing=None, resolver=resolver, now=now)
    assert ev3.resolved_locode == "OM_MAF"
    assert ev3.schedule_status == "stale_eta"

    # Vessel for orders
    vessel_orders = SimpleNamespace(
        mmsi=999000111,
        name="ORDERS SHIP",
        destination="FOR ORDERS",
        eta=now + timedelta(days=2),
        last_lat=25.0,
        last_lon=56.0,
        last_speed=8.0,
        operational_state="in_transit_laden",
    )
    ev4 = evaluate_vessel_schedule(vessel=vessel_orders, existing=None, resolver=resolver, now=now)
    assert ev4.schedule_status == "for_orders"
    assert ev4.route_geojson is None


def test_classify_arrived():
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    port = get_destination_resolver().get_by_locode("NLRTM")
    status, delay, _ = classify_schedule_status(
        now=now,
        operational_state="at_port",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=4.2,
        remaining_distance_nm=2.3,
        reported_eta=now - timedelta(hours=3),
        original_eta=now - timedelta(hours=3),
        calculated_eta=now + timedelta(minutes=12),
    )
    assert status == "arrived"
    assert delay == 3.0


def test_leap_year_feb_29_does_not_crash():
    """Regression: Feb 29 ETA >180d in the future must not raise ValueError on year shift."""
    resolver = get_destination_resolver()
    now = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)
    vessel = SimpleNamespace(
        mmsi=123456789,
        name="LEAP TANKER",
        destination="NLRTM",
        eta=datetime(2028, 2, 29, 12, 0, tzinfo=timezone.utc),
        last_lat=51.5,
        last_lon=3.0,
        last_speed=12.0,
        operational_state="in_transit_laden",
    )
    ev = evaluate_vessel_schedule(vessel=vessel, existing=None, resolver=resolver, now=now)
    assert ev.reported_eta == datetime(2027, 2, 28, 12, 0, tzinfo=timezone.utc)
    assert ev.schedule_status == "stale_eta"


def test_trans_pacific_route_wraps_longitudes_to_180():
    """Regression: searoute trans-Pacific routes must wrap longitudes into [-180, 180]."""
    # Tokyo (35.0, 140.0) -> San Francisco (37.8, -122.4)
    route = compute_sea_route(35.0, 140.0, 37.8, -122.4)
    assert route.route_type == "searoute"
    assert len(route.coordinates_latlon) >= 4
    for lat, lon in route.coordinates_latlon:
        assert -90.0 <= lat <= 90.0
        assert -180.0 <= lon <= 180.0, f"Unwrapped longitude leaked: {lon}"
    # End point must match San Francisco (-122.4), not +237.6
    assert abs(route.coordinates_latlon[-1][1] - (-122.4)) < 0.05


def test_slippage_delayed_never_reports_negative_delay_hours():
    """Regression: a vessel delayed via ETA slippage must report positive delay_hours."""
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    port = get_destination_resolver().get_by_locode("NLRTM")
    # Captain pushed ETA back by +30h so calc_eta is now 5h earlier than new reported_eta
    status, delay, slippage = classify_schedule_status(
        now=now,
        operational_state="in_transit_laden",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=500.0,
        remaining_distance_nm=270.0,
        reported_eta=now + timedelta(hours=40),
        original_eta=now + timedelta(hours=10),
        calculated_eta=now + timedelta(hours=35),
    )
    assert status == "delayed"
    assert slippage == 30.0
    assert delay == 30.0  # Positive, never -5.0!


def test_unconditional_stale_eta_cutoff_over_14_days():
    """Regression: ETAs >14 days old must be classified stale_eta even when <300nm from port."""
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    port = get_destination_resolver().get_by_locode("BEANR")
    status, delay, _ = classify_schedule_status(
        now=now,
        operational_state="in_transit_ballast",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=120.0,
        remaining_distance_nm=65.0,
        reported_eta=now - timedelta(days=30),
        original_eta=now - timedelta(days=31),
        calculated_eta=now + timedelta(hours=6),
    )
    assert status == "stale_eta"
    assert delay is None


def test_far_past_eta_over_1500nm_marked_stale():
    """Vessel >1500 nm from destination with yesterday's ETA is stale_eta, not +800h overdue."""
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    port = get_destination_resolver().get_by_locode("CNTXG")
    status, delay, _ = classify_schedule_status(
        now=now,
        operational_state="in_transit_laden",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=12000.0,
        remaining_distance_nm=8500.0,
        reported_eta=now - timedelta(hours=18),
        original_eta=now - timedelta(hours=18),
        calculated_eta=now + timedelta(days=30),
    )
    assert status == "stale_eta"
    assert delay is None


def test_hormuz_now_and_unrefreshed_eta_marked_stale():
    """ASPROUDA-style hormuz_now vessel or >5d unrefreshed AIS ETA must be stale_eta, not overdue."""
    now = datetime(2026, 11, 29, 20, 0, tzinfo=timezone.utc)
    port = get_destination_resolver().get_by_locode("AEJEA")

    # Case 1: hormuz_now vessel with no eta_updated_at and 7-day-old ETA
    status1, delay1, _ = classify_schedule_status(
        now=now,
        operational_state="in_transit_ballast",
        match_method="alias",
        dest_port=port,
        direct_dist_km=95.0,
        remaining_distance_nm=52.0,
        reported_eta=now - timedelta(days=7),
        original_eta=now - timedelta(days=7),
        calculated_eta=now + timedelta(hours=6),
        eta_updated_at=None,
        last_source="hormuz_now",
    )
    assert status1 == "stale_eta"
    assert delay1 is None

    # Case 2: eta_updated_at was 8 days ago -> stale_eta
    status2, _, _ = classify_schedule_status(
        now=now,
        operational_state="in_transit_ballast",
        match_method="alias",
        dest_port=port,
        direct_dist_km=95.0,
        remaining_distance_nm=52.0,
        reported_eta=now - timedelta(days=2),
        original_eta=now - timedelta(days=2),
        calculated_eta=now + timedelta(hours=6),
        eta_updated_at=now - timedelta(days=8),
        last_source="aisstream",
    )
    assert status2 == "stale_eta"

    # Case 3: Fresh eta_updated_at (2h ago) on a genuinely overdue vessel near port -> stays overdue
    status3, delay3, _ = classify_schedule_status(
        now=now,
        operational_state="in_transit_laden",
        match_method="alias",
        dest_port=port,
        direct_dist_km=95.0,
        remaining_distance_nm=52.0,
        reported_eta=now - timedelta(hours=18),
        original_eta=now - timedelta(hours=18),
        calculated_eta=now + timedelta(hours=5),
        eta_updated_at=now - timedelta(hours=2),
        last_source="aisstream",
    )
    assert status3 == "overdue"
    assert delay3 is not None and delay3 >= 23.0
