"""Which open encounters count as a transfer that is going on. The database part runs in tests/data_checks."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.config import settings
from app.services.sts_open_meetings import DETECTOR_INTERVAL, is_real_meeting, longest_silence

NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)
ENCOUNTER = {"rule": "contact", "lat": 10.0, "lon": -30.0, "start_time": NOW - timedelta(hours=3)}


def _track(headings, lat=10.0):
    return [
        SimpleNamespace(time=NOW - timedelta(minutes=30 * i), latitude=lat, longitude=-30.0, speed=0.1, heading=heading)
        for i, heading in enumerate(headings)
    ][::-1]


def test_a_meeting_stays_open_as_long_as_the_detector_holds_it():
    assert longest_silence() == timedelta(minutes=settings.STS_ENCOUNTER_GRACE_MIN) + DETECTOR_INTERVAL


@pytest.mark.parametrize(("headings", "expected"), [([10, 40, 70, 90], True), ([10, 11, 10, 12], False), ([10], False)])
def test_a_pair_in_a_port_area_must_swing_at_anchor(headings, expected):
    """Two ships at neighbouring jetties are close together as well."""
    in_port = {**ENCOUNTER, "rule": "anchorage"}
    assert is_real_meeting(in_port, _track(headings), _track(headings), NOW) is expected
    assert is_real_meeting(ENCOUNTER, _track(headings), _track(headings), NOW)


def test_a_ship_whose_track_is_elsewhere_did_not_meet():
    assert not is_real_meeting(ENCOUNTER, _track([10] * 6), _track([10] * 6, lat=10.5), NOW)
