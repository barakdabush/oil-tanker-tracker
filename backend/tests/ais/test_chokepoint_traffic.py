"""The comparison with normal, and what counts as "we could not hear"."""

from collections import Counter
from datetime import date, timedelta

from app.schemas.chokepoint import Last24Hours, OwnTraffic, PortWatchTraffic
from app.services.chokepoint_traffic import (
    _own_traffic,
    _verdict,
    compare_with_normal,
    days_we_heard,
    judge_own_count,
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


def _judge(ships, heard, portwatch, usual_silence=0.5, counted_from=date(2026, 7, 1)):
    return judge_own_count(ships, heard, portwatch, date(2026, 12, 27), counted_from, usual_silence)


def _december(*counts, start=date(2026, 12, 7)):
    return {start + timedelta(days=n): count for n, count in enumerate(counts) if count is not None}


def _passed(counts):
    return {day: ships for day, ships in counts.items() if ships}


# As stored on 27 December 2026: ours until 26 December (None: too few ships near the line), PortWatch until the 20th
HORMUZ = _december(8, 4, 9, 0, 3, 3, 3, 4, 2, 3, 3, 2, 4, 2, 3, None, 7, None, 4, None)
HORMUZ_PORTWATCH = _december(5, 0, 6, 0, 0, 1, 0, 1, 0, 0, 1, 0, 2, 0)
TAIWAN = _december(0, 1, None, 0, None, None, 0, None, None, None, 1, 2, None, 0, 1, 2, 5, 2, 8, 4)
TAIWAN_PORTWATCH = _december(51, 43, 39, 39, 31, 36, 50, 52, 38, 42, 43, 41, 45, 41)
SUEZ_PORTWATCH = _december(11, 14, 13, 9, 6, 24, 11, 15, 17, 7, 14, 13, 17, 17)
DOVER = _december(60, 70, 64, 57, 67, 57, 66, 64, 45, 40, 58, 61, 70, 86, 91, 62, start=date(2026, 12, 11))
DOVER_PORTWATCH = _december(52, 62, 52, 53, 52, 48, 53, 51, 50, 52, start=date(2026, 12, 11))


def test_hormuz_keeps_its_count_as_a_minimum():
    """On 22, 24 and 26 December fewer than 5 tankers were near the line, but 3 passed on the 26th."""
    ships = {**_passed(HORMUZ), date(2026, 12, 26): 3}
    count = _judge(ships, set(HORMUZ), HORMUZ_PORTWATCH, usual_silence=10.4)
    assert (count.hearing, count.is_minimum) == ("part", True)
    assert date(2026, 12, 26) in count.known_days
    assert date(2026, 12, 24) not in count.known_days  # No ship heard: unknown, not 0

    days = {day: Counter({"in": number}) for day, number in ships.items()}
    traffic = _own_traffic(count, days, None, date(2026, 12, 27))
    assert (traffic.per_day, traffic.is_minimum) == (round((2 + 3 + 7 + 4 + 3) / 7, 1), True)
    assert (traffic.normal_per_day, traffic.level) == (None, "unknown")


def test_taiwan_has_no_own_count():
    """We heard ships on each of the last 7 days, but only 3 of the 43 a day that PortWatch sees."""
    assert _judge(_passed(TAIWAN), set(TAIWAN), TAIWAN_PORTWATCH).hearing == "none"


def test_one_day_with_ships_near_suez_is_no_zero():
    heard = {date(2026, 12, 22)}
    assert _judge({}, heard, SUEZ_PORTWATCH) == ("none", frozenset(), False)
    assert _judge({date(2026, 12, 22): 1}, heard, SUEZ_PORTWATCH).hearing == "none"


def test_dover_is_heard_well():
    count = _judge(_passed(DOVER), set(DOVER), DOVER_PORTWATCH)
    assert (count.hearing, count.is_minimum) == ("good", False)
    assert count.known_days == set(DOVER)


def test_a_part_of_the_ships():
    bosporus = {day: 10 for day in DOVER}
    assert _judge(bosporus, set(bosporus), {day: 16 for day in DOVER_PORTWATCH}).hearing == "part"
    assert _judge(bosporus, set(bosporus), {}, usual_silence=9.0).hearing == "part"
    assert _judge(bosporus, set(bosporus), {}).hearing == "good"  # The Great Belt: not in PortWatch


def test_a_minimum_needs_a_finished_recount():
    ships = {date(2026, 12, 26): 3}
    assert _judge(ships, set(), {}, counted_from=date(2026, 12, 25)).hearing == "none"


def _own(level):
    return OwnTraffic(
        last_24_hours=Last24Hours(), per_day=5, is_minimum=False, inward_per_day=2, outward_per_day=3, normal_per_day=None, level=level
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
