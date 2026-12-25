"""Hull-size-aware STS detection, the oil-transfer estimate and the read-time filter.

Ship values come from real AIS tracks of December 2026.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import math
import uuid

import pytest

from app.services.sts_detector import match_encounter, merged_rule
from app.services.sts_event_filter import load_valid_sts_events
from app.types.sts import HullFix
from app.utils.sts_cargo import assess_cargo
from app.utils.sts_geometry import heading_difference_deg, heading_swing_deg, is_alongside


def _offset(lat, lon, north_m=0.0, east_m=0.0):
    return lat + north_m / 111_320.0, lon + east_m / (111_320.0 * math.cos(math.radians(lat)))


def _tanker(mmsi, lat, lon, *, length=333.0, beam=60.0, dwt=300_000.0):
    return SimpleNamespace(mmsi=mmsi, last_lat=lat, last_lon=lon, length=length, beam=beam, dwt=dwt)


def _vlcc_pair(across_m=70.0, along_m=0.0):
    """Two VLCCs off Melaka, both heading north; B is ``across_m`` to the east."""
    a = _tanker(1, 2.16, 102.18)
    b = _tanker(2, *_offset(2.16, 102.18, north_m=along_m, east_m=across_m))
    return a, b


def test_two_vlccs_alongside_are_found_beyond_fifty_metres():
    a, b = _vlcc_pair(across_m=73.0)
    rule = match_encounter(a, b, near_port=False, headings={1: 10.0, 2: 11.0}, active_rule=None)
    assert rule == "alongside"


def test_antennas_almost_touching_keep_the_original_rule_without_headings():
    a, b = _vlcc_pair(across_m=30.0)
    assert match_encounter(a, b, near_port=False, headings={}, active_rule=None) == "contact"


@pytest.mark.parametrize(
    "across_m, along_m, headings",
    [
        (73.0, 0.0, {}),  # no heading: cannot tell
        (73.0, 0.0, {1: 10.0, 2: 70.0}),  # not parallel
        (130.0, 0.0, {1: 0.0, 2: 0.0}),  # too far apart sideways
        (5.0, 260.0, {1: 0.0, 2: 0.0}),  # one behind the other
    ],
)
def test_neighbours_are_not_alongside(across_m, along_m, headings):
    a, b = _vlcc_pair(across_m=across_m, along_m=along_m)
    assert match_encounter(a, b, near_port=False, headings=headings, active_rule=None) is None


def test_opposite_headings_are_parallel():
    assert heading_difference_deg(90.0, 268.0) == pytest.approx(2.0)
    assert is_alongside(HullFix(0.0, 0.0, 0.0, 333, 60), HullFix(*_offset(0.0, 0.0, east_m=70), 180.0, 333, 60))


def test_open_encounter_survives_a_lagging_heading():
    a, b = _vlcc_pair()
    headings = {1: 10.0, 2: 60.0}
    assert match_encounter(a, b, near_port=False, headings=headings, active_rule="alongside") == "alongside"


def test_port_area_needs_two_large_tankers_side_by_side():
    a, b = _vlcc_pair()
    headings = {1: 0.0, 2: 0.0}
    assert match_encounter(a, b, near_port=True, headings=headings, active_rule=None) == "anchorage"
    barge = _tanker(2, b.last_lat, b.last_lon, length=115.0, beam=19.0, dwt=11_300.0)
    assert match_encounter(a, barge, near_port=True, headings=headings, active_rule=None) is None


def test_swing_separates_anchored_pairs_from_jetty_berths():
    assert heading_swing_deg([350.0, 40.0, 100.0, 200.0]) > 20.0
    assert heading_swing_deg([359.0, 0.0, 1.0, 0.0]) == pytest.approx(2.0)
    assert heading_swing_deg([10.0, 511.0, None]) is None


def test_comparable_series_keeps_contact_meetings():
    assert merged_rule(None, "alongside", True) == "alongside"
    assert merged_rule(None, "alongside", False) == "contact"  # stored before this rule
    assert merged_rule("alongside", "contact", False) == "contact"


def test_opposite_draft_changes_confirm_a_transfer():
    # DHT Amazon 21.5 -> 11.0 m, Bright Horizon 11.1 -> 20.1 m
    amazon, horizon = _tanker(10, 0, 0), _tanker(20, 0, 0)
    cargo = assess_cargo(amazon, horizon, -10.5, 9.0)
    assert (cargo.transfer, cargo.from_mmsi) == ("confirmed", 10)
    assert 800_000 < cargo.barrels < 2_100_000


def test_weaker_draft_evidence():
    big = _tanker(10, 0, 0)
    other = _tanker(20, 0, 0)
    barge = _tanker(30, 0, 0, length=115.0, beam=19.0, dwt=11_300.0)
    assert assess_cargo(big, other, None, 4.0).transfer == "possible"
    assert assess_cargo(big, other, None, 4.0).from_mmsi == 10
    assert assess_cargo(big, other, 0.0, 0.2).transfer == "unknown"
    assert assess_cargo(big, barge, 0.0, -2.0).transfer == "unlikely"


@pytest.mark.asyncio
@pytest.mark.parametrize("comparable_only, expected", [(False, {"anchorage", "contact"}), (True, {"contact"})])
@pytest.mark.usefixtures("no_other_recordings")
async def test_read_filter_keeps_anchorage_events_but_not_in_the_series(comparable_only, expected):
    def event(rule, lat, lon):
        return SimpleNamespace(
            id=uuid.uuid4(), vessel_a_mmsi=538000000 + len(rule), vessel_b_mmsi=636000000 + len(rule),
            start_time=datetime(2026, 12, 20, tzinfo=timezone.utc), end_time=None, lat=lat, lon=lon,
            distance_from_port_km=5.0, vessel_a_draft_change=None, vessel_b_draft_change=None,
            estimated_volume_barrels=None, status="detected", confidence=0.5, detection_rule=rule,
        )

    # Gibraltar anchorage (in port) and Laconian Gulf (offshore)
    rows = MagicMock()
    rows.scalars.return_value.all.return_value = [event("anchorage", 36.13, -5.38), event("contact", 36.45, 22.85)]
    empty = MagicMock()
    empty.all.return_value = []
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[rows, empty, empty])

    found = await load_valid_sts_events(
        db, start=datetime(2026, 12, 1, tzinfo=timezone.utc), comparable_only=comparable_only
    )
    assert {e.detection_rule for e in found} == expected
