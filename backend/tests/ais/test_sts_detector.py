"""Unit tests for STS port/zone exclusion, distance accuracy, and /api/alerts/sts-events filtering."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.api.alerts import list_sts_events
from app.services.sts_detector import is_in_or_near_port, nearest_unlocode_port_km
from app.utils.port_zones import parse_geojson_zone

@pytest.fixture(autouse=True)
def _skip_event_types(monkeypatch):
    """These tests script every database reply of the filter; types have their own tests."""
    monkeypatch.setattr("app.services.sts_classification.add_event_types", AsyncMock(side_effect=lambda _db, events: events))


def test_is_in_or_near_port_rejects_haifa_and_other_harbor_false_positives():
    # Haifa pier (32.8191, 35.0062) — previously reported as 438.1 km from port
    near_haifa, dist_haifa = is_in_or_near_port(32.8191, 35.0062)
    assert near_haifa is True
    assert dist_haifa < 5.0

    # Rotterdam Maasvlakte (51.9624, 4.0358)
    near_rtm, dist_rtm = is_in_or_near_port(51.9624, 4.0358)
    assert near_rtm is True
    assert dist_rtm < 10.0

    # Singapore Jurong (1.2778, 103.6458)
    near_sg, dist_sg = is_in_or_near_port(1.2778, 103.6458)
    assert near_sg is True
    assert dist_sg < 10.0

    # Izmit Gulf Turkey (40.7028, 29.4624)
    near_izmit, dist_izmit = is_in_or_near_port(40.7028, 29.4624)
    assert near_izmit is True
    assert dist_izmit < 10.0


def test_is_in_or_near_port_respects_postgis_berth_and_anchorage_polygons():
    # Synthetic offshore berth polygon around (25.15, 57.20) far from UN/LOCODE ports
    poly_zone = parse_geojson_zone(
        {
            "type": "Polygon",
            "coordinates": [[[57.10, 25.10], [57.30, 25.10], [57.30, 25.25], [57.10, 25.25], [57.10, 25.10]]],
        }
    )
    near_without_poly, dist_open = is_in_or_near_port(25.15, 57.20)
    assert near_without_poly is False
    assert dist_open > 20.0

    near_with_poly, _ = is_in_or_near_port(25.15, 57.20, port_zones=[(poly_zone, None)])
    assert near_with_poly is True


def test_is_in_or_near_port_preserves_real_offshore_sts_hotspots():
    # Laconian Gulf (Greece) real offshore STS hotspot (~14 km from nearest coastal town)
    near_lac, dist_lac = is_in_or_near_port(36.45, 22.85)
    assert near_lac is False
    assert 10.0 <= dist_lac < 25.0

    # Malacca Eastern OPL offshore STS zone
    near_eopl, dist_eopl = is_in_or_near_port(1.95, 104.70)
    assert near_eopl is False
    assert dist_eopl > 20.0

    # Direct distance helper check
    assert nearest_unlocode_port_km(32.8191, 35.0062) < 5.0


@pytest.mark.asyncio
async def test_list_sts_events_filters_in_port_rows_and_corrects_port_distance():
    now = datetime(2026, 12, 4, 6, 0, 0, tzinfo=timezone.utc)
    haifa_evt = SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=209969000,
        vessel_b_mmsi=636015372,
        start_time=now,
        end_time=now,
        lat=32.8191,
        lon=35.0062,
        distance_from_port_km=438.1,
        vessel_a_draft_change=None,
        vessel_b_draft_change=None,
        estimated_volume_barrels=None,
        status="detected",
        confidence=0.5,
    )
    offshore_evt = SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=538001111,
        vessel_b_mmsi=538002222,
        start_time=now,
        end_time=now,
        lat=36.45,
        lon=22.85,
        distance_from_port_km=350.0,  # Stale inflated distance from small ports table
        vessel_a_draft_change=0.8,
        vessel_b_draft_change=-0.7,
        estimated_volume_barrels=None,
        status="confirmed",
        confidence=0.8,
    )

    events_result = MagicMock()
    events_result.scalars.return_value.all.return_value = [haifa_evt, offshore_evt]

    ports_result = MagicMock()
    ports_result.all.return_value = []

    executed_queries = []

    async def fake_execute(stmt):
        executed_queries.append(stmt)
        if len(executed_queries) == 1:
            return events_result
        return ports_result

    db = MagicMock()
    db.execute = AsyncMock(side_effect=fake_execute)

    res = await list_sts_events(status=None, days=30, limit=50, deduplicate=True, db=db)

    # Haifa event must be excluded; Laconian Gulf event preserved with corrected port distance
    assert len(res) == 1
    assert res[0].vessel_a_mmsi == 538001111
    assert res[0].distance_from_port_km is not None
    assert 10.0 <= res[0].distance_from_port_km < 25.0

    # Verify SQL query applies commercial_tanker_filter on both outer-joined vessels
    sql_str = str(executed_queries[0])
    assert "LEFT OUTER JOIN vessels" in sql_str
    assert "length IS NULL" in sql_str


def test_sts_requires_hull_to_hull_proximity():
    from app.config import settings
    from app.services.sts_detector import is_sts_proximity

    assert settings.STS_PROXIMITY_M <= 50.0
    assert is_sts_proximity(15.0) is True
    assert is_sts_proximity(49.0) is True
    # 250 m / 2 km apart (the old false-positive range) must no longer qualify
    assert is_sts_proximity(250.0) is False
    assert is_sts_proximity(2000.0) is False


def test_are_likely_same_vessel_blocks_surrogate_self_sts_and_preserves_distinct_pairs():
    from app.services.hormuz_now_ingestion import are_likely_same_vessel

    assert are_likely_same_vessel(
        750907000,
        996928383,
        name_a="MT. SHELIF",
        name_b="SHELIF",
        length_a=340.0,
        length_b=340.0,
    ) is True
    assert are_likely_same_vessel(
        355201000,
        990712876,
        name_a="MT RI CHU   !",
        name_b="RI CHU",
        length_a=115.0,
        length_b=115.0,
    ) is True
    assert are_likely_same_vessel(
        750907000,
        996928383,
        imo_a=9102241,
        imo_b=9102241,
    ) is True
    # Distinct valid IMOs prove different vessels even if names resemble each other
    assert are_likely_same_vessel(
        357299000,
        996991515,
        imo_a=9102241,
        imo_b=9441245,
        name_a="SHELIF",
        name_b="SHELIF",
        length_a=340.0,
        length_b=340.0,
    ) is False
    assert are_likely_same_vessel(
        357299000,
        996991515,
        name_a="AMELIA",
        name_b="LAHORE",
        length_a=129.0,
        length_b=237.0,
    ) is False
    assert are_likely_same_vessel(
        511101659,
        999302246,
        name_a="M T PAHAL",
        name_b="PAHAL",
        length_a=180.0,
        length_b=180.0,
    ) is True
    assert are_likely_same_vessel(
        538001111,
        538002222,
        name_a="NORDIC PRIDE",
        name_b="NORDIC STAR",
        length_a=250.0,
        length_b=245.0,
    ) is False
    # Substring containment alone must NEVER match unrelated vessels
    for syn_name, real_name in (
        ("AL BATEEN", "ALBA"),
        ("DANDELION", "LION"),
        ("CHAI", "KING CHAIN"),
        ("LOYALTY", "CARIBBEAN LOYALTY"),
        ("FORT", "DRAGON FORTUNE"),
        ("YASA STARLING", "STARLING"),
    ):
        assert are_likely_same_vessel(
            996160848,
            650000125,
            name_a=syn_name,
            name_b=real_name,
            length_a=180.0,
            length_b=180.0,
        ) is False


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_other_recordings")
async def test_list_sts_events_filters_self_sts_surrogate_duplicates():
    now = datetime(2026, 12, 6, 6, 0, 0, tzinfo=timezone.utc)
    shelif_self_evt = SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=750907000,
        vessel_b_mmsi=996928383,
        start_time=now,
        end_time=now,
        lat=25.7154,
        lon=55.0933,
        distance_from_port_km=42.0,
        vessel_a_draft_change=None,
        vessel_b_draft_change=None,
        estimated_volume_barrels=None,
        status="detected",
        confidence=0.4,
    )
    real_offshore_evt = SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=538001111,
        vessel_b_mmsi=538002222,
        start_time=now,
        end_time=now,
        lat=36.45,
        lon=22.85,
        distance_from_port_km=14.5,
        vessel_a_draft_change=0.8,
        vessel_b_draft_change=-0.7,
        estimated_volume_barrels=450000.0,
        status="confirmed",
        confidence=0.85,
    )

    events_result = MagicMock()
    events_result.scalars.return_value.all.return_value = [shelif_self_evt, real_offshore_evt]

    ports_result = MagicMock()
    ports_result.all.return_value = []

    vessels_result = MagicMock()
    vessels_result.all.return_value = [
        SimpleNamespace(mmsi=750907000, name="MT. SHELIF", imo=9102241, length=340.0),
        SimpleNamespace(mmsi=996928383, name="SHELIF", imo=None, length=340.0),
        SimpleNamespace(mmsi=538001111, name="NORDIC PRIDE", imo=9300001, length=250.0),
        SimpleNamespace(mmsi=538002222, name="NORDIC STAR", imo=9300002, length=245.0),
    ]

    db = MagicMock()
    db.execute = AsyncMock(side_effect=[events_result, ports_result, vessels_result])

    res = await list_sts_events(status=None, days=30, limit=50, deduplicate=True, db=db)

    assert len(res) == 1
    assert res[0].vessel_a_mmsi == 538001111
    assert res[0].vessel_b_mmsi == 538002222
    assert res[0].vessel_a_name == "NORDIC PRIDE"
    assert res[0].vessel_b_name == "NORDIC STAR"


@pytest.mark.asyncio
async def test_cleanup_synthetic_duplicates_retires_ghost_and_deletes_self_sts():
    from contextlib import asynccontextmanager
    from app.services.position_cleanup import cleanup_synthetic_duplicates

    @asynccontextmanager
    async def _nested_cm():
        yield

    now = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)

    shelif_real = SimpleNamespace(
        mmsi=750907000,
        name="MT. SHELIF",
        imo=9102241,
        length=340.0,
        dwt=None,
        flag=None,
        last_lat=25.7161,
        last_lon=55.0935,
        last_seen=now,
    )
    shelif_syn = SimpleNamespace(
        mmsi=996928383,
        name="SHELIF",
        imo=None,
        length=340.0,
        dwt=300361.0,
        flag="GY",
        last_lat=25.7161,
        last_lon=55.0935,
        last_seen=now,
        operational_state="idle_drifting",
    )
    rotterdam_almira = SimpleNamespace(
        mmsi=244670433,
        name="ALMIRA",
        imo=None,
        length=110.0,
        dwt=None,
        flag="KN",
        last_lat=51.87,
        last_lon=4.32,
        last_seen=now,
    )
    hormuz_almira_syn = SimpleNamespace(
        mmsi=995555555,
        name="ALMIRA",
        imo=None,
        length=110.0,
        dwt=11000.0,
        flag="KM",
        last_lat=25.34,
        last_lon=56.56,
        last_seen=now,
        operational_state="idle_drifting",
    )
    nordic_a = SimpleNamespace(
        mmsi=538001111, name="NORDIC PRIDE", imo=9300001, length=250.0,
        dwt=None, flag=None, last_lat=36.45, last_lon=22.85, last_seen=now,
    )
    nordic_b = SimpleNamespace(
        mmsi=538002222, name="NORDIC STAR", imo=9300002, length=245.0,
        dwt=None, flag=None, last_lat=36.45, last_lon=22.85, last_seen=now,
    )

    self_sts_evt = SimpleNamespace(id=uuid.uuid4(), vessel_a_mmsi=750907000, vessel_b_mmsi=996928383)
    real_sts_evt = SimpleNamespace(id=uuid.uuid4(), vessel_a_mmsi=538001111, vessel_b_mmsi=538002222)

    def _scal_res(items):
        r = MagicMock()
        r.scalars.return_value.all.return_value = items
        return r

    # Dry run: reports duplicate ghost + self-STS without modifying DB or committing
    db_dry = MagicMock()
    db_dry.execute = AsyncMock(
        side_effect=[
            _scal_res([shelif_syn, hormuz_almira_syn]),
            _scal_res([shelif_real, rotterdam_almira, nordic_a, nordic_b]),
            _scal_res([self_sts_evt, real_sts_evt]),
        ]
    )
    db_dry.commit = AsyncMock()

    dry = await cleanup_synthetic_duplicates(db_dry, dry_run=True)
    assert dry["retired_count"] == 1
    assert dry["deleted_sts_count"] == 1
    assert dry["retired_synthetic_vessels"][0]["synthetic_mmsi"] == 996928383
    assert dry["deleted_self_sts_events"][0]["vessel_a_mmsi"] == 750907000
    assert shelif_syn.last_lat == 25.7161
    assert shelif_real.dwt is None
    db_dry.commit.assert_not_awaited()

    # Real run: retires SHELIF ghost, backfills dwt/flag, leaves Rotterdam/Hormuz ALMIRA untouched, deletes self-STS
    db_real = MagicMock()
    db_real.begin_nested = MagicMock(side_effect=_nested_cm)
    db_real.execute = AsyncMock(
        side_effect=[
            _scal_res([shelif_syn, hormuz_almira_syn]),
            _scal_res([shelif_real, rotterdam_almira, nordic_a, nordic_b]),
            MagicMock(),  # AISGap update
            MagicMock(),  # ChokepointTransit update
            _scal_res([self_sts_evt, real_sts_evt]),
            MagicMock(),  # STSEvent delete
        ]
    )
    db_real.commit = AsyncMock()

    real = await cleanup_synthetic_duplicates(db_real, dry_run=False)
    assert real["retired_count"] == 1
    assert real["deleted_sts_count"] == 1
    assert shelif_syn.last_lat is None
    assert shelif_syn.last_lon is None
    assert shelif_syn.operational_state is None
    assert shelif_real.dwt == 300361.0
    assert shelif_real.flag == "GY"
    assert hormuz_almira_syn.last_lat == pytest.approx(25.34)
    db_real.commit.assert_awaited_once()

