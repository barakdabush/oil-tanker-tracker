"""How long a ship lies in a port when we do not hear it all the time."""

from datetime import datetime, timedelta, timezone

from app.types.port_stays import HeardInterval, Lying
from app.utils.port_stays import find_lying, find_stays

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
HOUSTON = 35
HERE, NEAR_BY, FAR = (29.35, -94.6), (29.355, -94.6), (29.5, -94.6)


def at(hours):
    return T0 + timedelta(hours=hours)


def heard(state, start, end, place=HERE, port=None):
    in_port = state in ("at_port", "anchored_waiting")
    return HeardInterval(state, port or (HOUSTON if in_port else None), at(start), None if end is None else at(end), *place)


ARRIVES = heard("in_transit_laden", -20, 0, FAR)


def test_a_ship_that_is_heard_again_at_the_same_place_keeps_its_arrival():
    track = [ARRIVES, heard("anchored_waiting", 0, 30), heard("dark", 30, 40), heard("anchored_waiting", 40, None, NEAR_BY)]
    lay = Lying(HOUSTON, "anchored_waiting", at(0), True)
    assert find_lying(track) == [None, lay, lay, lay]


def test_after_a_silence_the_arrival_is_unknown_when_the_ship_moved_or_was_silent_too_long():
    unknown = Lying(HOUSTON, "anchored_waiting", at(40), False)
    for end, place in ((40, FAR), (30 + 43, HERE), (40, (None, None))):  # 43 hours, and 6 before it was called silent
        track = [ARRIVES, heard("anchored_waiting", 0, 30), heard("dark", 30, end), heard("anchored_waiting", end, None, place)]
        found = find_lying(track)
        assert found[2] is None and found[3] == unknown._replace(since=at(end))
    joined = [ARRIVES, heard("anchored_waiting", 0, 30), heard("out_of_range", 30, 72), heard("anchored_waiting", 72, None)]
    assert find_lying(joined)[3].since == at(0)


def test_a_ship_that_comes_in_during_a_silence_lies_there_at_least_since_it_was_heard():
    track = [heard("in_transit_laden", -40, -20, FAR), heard("dark", -20, 5, FAR), heard("anchored_waiting", 5, None)]
    assert find_lying(track)[2] == Lying(HOUSTON, "anchored_waiting", at(5), False)
    assert find_lying(track[2:]) == [Lying(HOUSTON, "anchored_waiting", at(5), False)]  # No history before it
    stored = Lying(HOUSTON, "anchored_waiting", at(-100), True)
    assert find_lying(track[2:], stored) == [stored]


def test_a_berth_that_was_reached_in_a_silence_has_no_known_start():
    track = [
        ARRIVES, heard("anchored_waiting", 0, 10), heard("dark", 10, 20), heard("at_port", 20, 50),
        heard("in_transit_ballast", 50, None, FAR),
    ]
    assert find_lying(track)[2:4] == [Lying(HOUSTON, "anchored_waiting", at(0), True), Lying(HOUSTON, "at_port", at(20), False)]
    (stay,) = find_stays(track, at(100))
    assert (stay.arrival_time, stay.arrival_known, stay.wait_known) == (at(0), True, False)
    assert (stay.departure_time, stay.departure_known) == (at(50), True)


def test_a_silence_does_not_cut_a_visit_in_two():
    track = [
        ARRIVES, heard("anchored_waiting", 0, 10), heard("at_port", 10, 20), heard("dark", 20, 45), heard("at_port", 45, 60),
        heard("in_transit_ballast", 60, None, FAR),
    ]
    (stay,) = find_stays(track, at(100))
    assert (stay.arrival_time, stay.berth_start, stay.departure_time) == (at(0), at(10), at(60))
    assert (stay.wait_hours, stay.wait_known, stay.arrival_known, stay.departure_known) == (10, True, True, True)

    # Heard again elsewhere in the port: two visits, and neither end of the silence is known
    track[4] = heard("at_port", 45, 60, FAR)
    first, second = find_stays(track, at(100))
    assert (first.departure_time, first.departure_known) == (at(20), False)
    assert (second.arrival_time, second.arrival_known, second.wait_known) == (at(45), False, False)


def test_a_visit_ends_when_it_is_sure_that_the_ship_left():
    silent = [ARRIVES, heard("at_port", 0, 20), heard("dark", 20, None)]
    assert find_stays(silent, at(61))[0].departure_time is None  # It can still lie there
    (stay,) = find_stays(silent, at(62))
    assert (stay.departure_time, stay.departure_known) == (at(20), False)

    sailing = [ARRIVES, heard("at_port", 0, 20), heard("in_transit_ballast", 20, None, FAR)]
    assert find_stays(sailing, at(22))[0].departure_time is None  # As a port call: a short break
    assert find_stays(sailing, at(23))[0].departure_time == at(20)
    assert find_stays([ARRIVES, heard("at_port", 0, None)], at(30))[0].departure_time is None


def test_a_visit_without_a_berth_or_to_another_port_is_not_joined():
    assert find_stays([ARRIVES, heard("anchored_waiting", 0, 30), heard("in_transit_laden", 30, None)], at(90)) == []
    track = [ARRIVES, heard("at_port", 0, 10), heard("dark", 10, 20), heard("at_port", 20, None, port=38)]
    assert [stay.port_id for stay in find_stays(track, at(30))] == [HOUSTON, 38]
    assert find_lying(track)[2] is None
