"""Regression unit tests covering all backend fixes from the web app UI/data audit."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.alerts import list_dark_fleet
from app.api.analytics import get_dashboard, get_fleet_status, get_sanctioned_vessels
from app.api.system import _normalize_ais_sources
from app.models import Vessel
from app.services.destination_resolver import get_destination_resolver, normalize_region
from app.services.ofac_fetcher import clean_ofac_program, parse_ofac_sdn_csv
from app.services.schedule_evaluator import (
    classify_schedule_status,
    evaluate_vessel_schedule,
)


def test_normalize_ais_sources_separates_feeds_and_telemetry():
    now = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc)
    raw = {
        "aisstream": {
            "messages_received": 12450,
            "tanker_positions": 810,
            "last_message_at": (now - timedelta(seconds=20)).isoformat(),
        },
        "openwaters": {
            "messages_received": 900,
            "tanker_positions": 75,
            "last_message_at": (now - timedelta(minutes=25)).isoformat(),  # stale > 10m
        },
        "hormuz_now": {
            "messages_received": 45,
            "tanker_positions": 12,
            "last_message_at": (now - timedelta(minutes=12)).isoformat(),  # healthy polling <= 20m
        },
        "known_tankers": 11065,
        "known_short_vessels": 482,
        "pending_positions": 14,
    }

    feeds, telemetry = _normalize_ais_sources(raw, now=now)

    assert set(feeds.keys()) == {"aisstream", "openwaters", "hormuz_now"}
    assert feeds["aisstream"]["connected"] is True
    assert feeds["aisstream"]["messages_received"] == 12450
    assert feeds["openwaters"]["connected"] is False
    assert feeds["hormuz_now"]["connected"] is True

    assert telemetry == {
        "known_tankers": 11065,
        "known_short_vessels": 482,
        "pending_positions": 14,
    }


def test_repeat_voyage_resets_original_eta_and_avoids_231_day_phantom_delay():
    resolver = get_destination_resolver()
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)

    # Vessel repeats voyage to Antwerp (BEANR) with fresh ETA 17 days out,
    # while existing VesselSchedule row still holds a 231-day-old original_eta.
    vessel = SimpleNamespace(
        mmsi=273456000,
        name="VOSTOCHNY PROSPECT",
        destination="BE ANR",
        eta=now + timedelta(days=17),
        eta_updated_at=now - timedelta(minutes=15),
        last_lat=36.0,
        last_lon=-5.3,
        last_speed=12.5,
        operational_state="in_transit_laden",
        last_source="aisstream",
    )
    existing = SimpleNamespace(
        resolved_locode="BEANR",
        original_eta=now - timedelta(days=214),
        reported_eta=now - timedelta(days=214),
        schedule_status="delayed",
        route_geojson=None,
        remaining_distance_nm=None,
        last_routed_lat=None,
        last_routed_lon=None,
        voyage_started_at=now - timedelta(days=220),
    )

    ev = evaluate_vessel_schedule(vessel=vessel, existing=existing, resolver=resolver, now=now)

    assert ev.is_repeat_voyage is True
    assert ev.original_eta == vessel.eta
    assert ev.eta_slippage_hours == 0.0
    assert ev.schedule_status == "on_time"


def test_implausible_cross_voyage_slippage_clamped_while_real_36h_creep_flagged():
    port = get_destination_resolver().get_by_locode("NLRTM")
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)

    # Implausible 85-day gap between original_eta and reported_eta should be ignored
    status_giant, delay_giant, slip_giant = classify_schedule_status(
        now=now,
        operational_state="in_transit_laden",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=15.0,
        remaining_distance_nm=8.0,
        reported_eta=now + timedelta(hours=1),
        original_eta=now - timedelta(days=85),
        calculated_eta=now + timedelta(minutes=45),
    )
    assert slip_giant is None
    assert status_giant == "on_time"

    # Genuine +36h slippage on an active voyage must still classify as delayed
    status_real, delay_real, slip_real = classify_schedule_status(
        now=now,
        operational_state="in_transit_laden",
        match_method="unlocode",
        dest_port=port,
        direct_dist_km=400.0,
        remaining_distance_nm=220.0,
        reported_eta=now + timedelta(hours=56),
        original_eta=now + timedelta(hours=20),
        calculated_eta=now + timedelta(hours=18),
    )
    assert status_real == "delayed"
    assert slip_real == 36.0
    assert delay_real == 36.0


def test_destination_resolver_frankfurt_ghent_and_region_normalization():
    resolver = get_destination_resolver()

    # Frankfurt -> Frankfurt am Main (DEFRA, NW Europe), not Frankfort, Michigan (USFNF)
    res_ff = resolver.resolve("FRANKFURT", vessel_lat=51.8, vessel_lon=4.5)
    assert res_ff.port is not None
    assert res_ff.port.locode == "DEFRA"
    assert res_ff.port.region == "NW Europe"

    # Common typo "FRANKFORT" near Rotterdam -> DEFRA; near Lake Michigan -> USFNF
    res_ft_eu = resolver.resolve("FRANKFORT", vessel_lat=51.9, vessel_lon=4.4)
    assert res_ft_eu.port is not None and res_ft_eu.port.locode == "DEFRA"
    res_ft_us = resolver.resolve("FRANKFORT", vessel_lat=44.5, vessel_lon=-86.3)
    assert res_ft_us.port is not None and res_ft_us.port.locode == "USFNF"

    # Ghent -> Gent (BEGNE, NW Europe) near North Sea; USGHE near Kentucky
    res_gh_eu = resolver.resolve("GHENT", vessel_lat=51.2, vessel_lon=3.8)
    assert res_gh_eu.port is not None and res_gh_eu.port.locode == "BEGNE"
    res_gh_us = resolver.resolve("GHENT", vessel_lat=38.7, vessel_lon=-85.0)
    assert res_gh_us.port is not None and res_gh_us.port.locode == "USGHE"

    # Canonical US Gulf region deduplication
    assert normalize_region("US Gulf") == "US Gulf & Carib"
    assert normalize_region("US Gulf / Carib") == "US Gulf & Carib"
    assert normalize_region("NW Europe") == "NW Europe"


def test_clean_ofac_program_and_csv_parser():
    assert clean_ofac_program("UKRAINE-EO13662] [RUSSIA-EO14024") == "UKRAINE-EO13662 · RUSSIA-EO14024"
    assert clean_ofac_program("[IRAN] ; [IRAN]; SDGT") == "IRAN · SDGT"
    assert clean_ofac_program("-0-") is None

    csv_row = (
        '99001,"SHADOW TANKER","vessel","UKRAINE-EO13662] [RUSSIA-EO14024","-0-","ABCD",'
        '"Crude Oil Tanker","150000","80000","Russia","OWNER","IMO 9123456; MMSI 273123456."\n'
    )
    records = parse_ofac_sdn_csv(csv_row)
    assert len(records) == 1
    assert records[0]["program"] == "UKRAINE-EO13662 · RUSSIA-EO14024"
    assert records[0]["flag"] == "Russia"


@pytest.mark.asyncio
async def test_fleet_status_and_dashboard_report_real_cargo_and_congested_counts():
    # Sequence of queries in get_fleet_status:
    # 1: total, 2: in_transit, 3: at_port, 4: loaded, 5: ballast, 6: currently_dark, 7: out_of_range
    fleet_scalar_vals = [120, 70, 35, 55, 42, 9, 4]
    fleet_idx = 0

    async def fake_fleet_exec(stmt):
        nonlocal fleet_idx
        res = MagicMock()
        res.scalar.return_value = fleet_scalar_vals[fleet_idx]
        fleet_idx += 1
        return res

    db_fleet = MagicMock()
    db_fleet.execute = AsyncMock(side_effect=fake_fleet_exec)
    fleet = await get_fleet_status(db=db_fleet)
    assert fleet.total_vessels == 120
    assert fleet.in_transit == 70
    assert fleet.at_port == 35
    assert fleet.loaded == 55
    assert fleet.ballast == 42
    assert fleet.currently_dark == 9
    assert fleet.out_of_range == 4

    # Sequence of queries in get_dashboard:
    # 1..8 scalars (total, in_transit, at_port, loaded, ballast, currently_dark, out_of_range,
    #   ongoing_sts)
    # 9: chokepoints list (get_chokepoint_statuses -> 1: Chokepoints, 2: active counts)
    # 11: recent_cargo_events
    # 12: daily_volume scalar
    dash_scalars = [120, 70, 35, 55, 42, 9, 4, 3]
    cp_malacca = SimpleNamespace(
        id=1, name="Malacca", region="SE Asia", avg_daily_oil_flow_mbd=16.0, congestion_threshold=20
    )
    cp_hormuz = SimpleNamespace(
        id=2, name="Hormuz", region="Persian Gulf", avg_daily_oil_flow_mbd=21.0, congestion_threshold=20
    )
    call_no = 0

    async def fake_dash_exec(stmt):
        nonlocal call_no
        call_no += 1
        res = MagicMock()
        if call_no <= 8:
            res.scalar.return_value = dash_scalars[call_no - 1]
        elif call_no == 9:
            res.scalars.return_value.all.return_value = [cp_malacca, cp_hormuz]
        elif call_no == 10:
            res.all.return_value = [
                SimpleNamespace(chokepoint_id=1, active_count=45),  # > 20 * 1.5 => congested
                SimpleNamespace(chokepoint_id=2, active_count=18),  # normal
            ]
        elif call_no == 11:
            res.all.return_value = []
        else:
            res.scalar.return_value = 5_000_000.0
        return res

    db_dash = MagicMock()
    db_dash.execute = AsyncMock(side_effect=fake_dash_exec)
    dash = await get_dashboard(db=db_dash)
    assert dash.fleet.loaded == 55
    assert dash.fleet.ballast == 42
    assert dash.congested_chokepoints == 1
    assert dash.active_alerts == 9 + 3 + 1  # out-of-range ships are not alerts
    assert dash.fleet.out_of_range == 4
    assert dash.daily_volume_barrels == 5_000_000.0


@pytest.mark.asyncio
async def test_sanctions_endpoint_cleans_program_and_dark_fleet_enriches_vessel_name():
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
    sanc_call = 0

    async def fake_sanc_exec(stmt, params=None):
        nonlocal sanc_call
        sanc_call += 1
        res = MagicMock()
        if sanc_call == 1:
            res.scalar.return_value = 115
        elif sanc_call == 2:
            res.scalars.return_value.all.return_value = [
                Vessel(mmsi=273123456, imo=9074729, name="SUNRISE", flag="Russia", last_seen=now),
                Vessel(mmsi=256862000, imo=9516258, name="KOURION"),  # its MMSI is listed for another IMO
            ]
        else:
            res.all.return_value = [
                (9074729, None, "SUNRISE", "UKRAINE-EO13662] [RUSSIA-EO14024", None),
                (9218492, 256862000, "ANOTHER SHIP", "IRAN", None),
            ]
        return res

    db_sanc = MagicMock()
    db_sanc.execute = AsyncMock(side_effect=fake_sanc_exec)
    sanc_data = await get_sanctioned_vessels(limit=20, db=db_sanc)
    assert sanc_data["total_ofac_vessels"] == 115
    assert [ship["mmsi"] for ship in sanc_data["vessels"]] == [273123456]
    assert sanc_data["vessels"][0]["program"] == "UKRAINE-EO13662 · RUSSIA-EO14024"
    assert sanc_data["vessels"][0]["flag"] == "Russia"

    # Dark fleet list_dark_fleet populates vessel_name and queries severity ordering
    import uuid

    gap_row = SimpleNamespace(
        id=uuid.uuid4(),
        mmsi=538009999,
        gap_start=now - timedelta(hours=10),
        gap_end=None,
        last_known_lat=25.1,
        last_known_lon=56.3,
        reappear_lat=None,
        reappear_lon=None,
        distance_jumped_km=None,
        status="dark",
        spoofing_suspected=False,
        near_port_on_reappear=None,
    )
    executed_dark = []

    async def fake_dark_exec(stmt):
        executed_dark.append(stmt)
        res = MagicMock()
        res.all.return_value = [(gap_row, "DARK PHOENIX")]
        return res

    db_dark = MagicMock()
    db_dark.execute = AsyncMock(side_effect=fake_dark_exec)
    gaps = await list_dark_fleet(status="dark,extended_dark", limit=50, db=db_dark)
    assert len(gaps) == 1
    assert gaps[0].vessel_name == "DARK PHOENIX"
    assert "CASE" in str(executed_dark[0]).upper()
