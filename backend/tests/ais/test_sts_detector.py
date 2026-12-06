"""Unit tests for STS port/zone exclusion, distance accuracy, and /api/alerts/sts-events filtering."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.api.alerts import list_sts_events
from app.services.sts_detector import is_in_or_near_port, nearest_unlocode_port_km
from app.utils.port_zones import parse_geojson_zone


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
