"""The comparison with normal, and what counts as "we could not hear"."""

from datetime import date, timedelta

from app.schemas.chokepoint import Last24Hours, OwnTraffic, PortWatchTraffic
from app.services.chokepoint_traffic import (
    _hearing,
    _verdict,
    compare_with_normal,
    days_we_heard,
    share_we_hear,
)
from app.services.portwatch_fetcher import CHOKEPOINT_PORTIDS, PRICE_MODEL_PORTIDS

TODAY = date(2026, 12, 26)


def _days(*counts):
    """The last count is of today."""
    return {TODAY - timedelta(days=age): count for age, count in enumerate(reversed(counts))}


def _compare(daily):
    return compare_with_normal(daily, TODAY, 28, 10)


def test_a_closed_strait_is_far_below():
    comparison = _compare(_days(*[40] * 28, *[2] * 7))
    assert (comparison.per_day, comparison.normal_per_day, comparison.level) == (2, 40, "far_below")


def test_levels():
    assert _compare(_days(*[40] * 28, *[26] * 7)).level == "below"
    assert _compare(_days(*[40] * 28, *[38] * 7)).level == "normal"
    assert _compare(_days(*[40] * 28, *[65] * 7)).level == "above"


def test_a_few_ships_more_or_less_say_nothing():
    assert _compare(_days(*[2] * 28, *[1] * 7)).level == "normal"


def test_days_without_data_are_not_zero():
    daily = _days(*[40] * 28, None, None, 40, 40, 40, 40, 40)
    assert _compare(daily).per_day == 40
    assert _compare(_days(*[40] * 28, *[None] * 4, 40, 40, 40)).level == "unknown"


def test_too_short_a_past_gives_no_verdict():
    assert _compare(_days(*[40] * 5, *[2] * 7)).level == "unknown"


def test_the_future_does_not_change_the_answer():
    daily = _days(*[40] * 28, *[2] * 7)
    later = {**daily, TODAY + timedelta(days=1): 500}
    assert _compare(later) == _compare(daily)


def test_a_day_with_almost_no_ship_near_the_line_has_no_data():
    heard = days_we_heard(_days(100, 110, 90, 0, 12, 95))
    assert TODAY - timedelta(days=2) not in heard and TODAY - timedelta(days=1) not in heard
    assert len(heard) == 4
    assert days_we_heard(_days(0, 0, 2)) == set()  # Suez: we never hear more than a few


def test_the_share_we_hear_uses_the_same_days():
    own = _days(10, 10, 10, 10, 10, None, 10)
    assert share_we_hear(own, _days(20, 20, 20, 20, 20, 500, 20)) == 0.5
    assert share_we_hear(_days(10), _days(20)) is None


def test_hearing():
    week = {TODAY - timedelta(days=age) for age in range(1, 8)}
    assert _hearing(week, TODAY, 0.95, 0.5) == "good"
    assert _hearing(week, TODAY, 0.6, 0.5) == "part"  # The Bosporus
    assert _hearing(week, TODAY, 3.8, 9.0) == "part"  # Hormuz: most ships are silent for hours
    assert _hearing(set(), TODAY, None, 0.0) == "none"


def _own(level):
    return OwnTraffic(
        last_24_hours=Last24Hours(), per_day=5, inward_per_day=2, outward_per_day=3, normal_per_day=None, level=level
    )


def _portwatch(level, per_day=20.0, year_ago=20.0):
    return PortWatchTraffic(last_day=TODAY, per_day=per_day, normal_per_day=20, year_ago_per_day=year_ago, level=level)


def test_the_verdict_rests_on_the_source_that_hears_best():
    assert _verdict("good", _own("below"), _portwatch("normal")) == ("below", "own", "normal")
    assert _verdict("part", _own("below"), _portwatch("normal")) == ("normal", "portwatch", "normal")
    assert _verdict("good", _own("unknown"), None) == ("unknown", None, None)


def test_a_strait_closed_for_most_of_the_year_is_still_unusual():
    """Hormuz: 1 or 2 a day since March, so compared with the past year that looks normal."""
    for level in ("normal", "far_below"):
        assert _verdict("part", None, _portwatch(level, 0.6, 25.7)) == ("far_below", "portwatch", "year_ago")


def test_new_portwatch_places_do_not_change_the_price_model():
    assert PRICE_MODEL_PORTIDS == tuple(f"chokepoint{i}" for i in range(1, 16))
    assert len(CHOKEPOINT_PORTIDS) == 20
