"""A silence at the berth does not end a port call."""

from datetime import datetime, timedelta, timezone

from app.utils.port_calls import StateInterval, find_berthings, group_port_calls

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
BERTH = (27.83, -97.49)
AT_SEA = (27.60, -96.90)


def iv(state, start_h, end_h, place=BERTH, port=None):
    if state == "at_port":
        port = 7
    end = None if end_h is None else T0 + timedelta(hours=end_h)
    return StateInterval(state, port, T0 + timedelta(hours=start_h), end, *place)


def _calls(intervals, now_h=300):
    return group_port_calls(intervals, T0 + timedelta(hours=now_h))


def _hours(calls):
    return [((c.arrival_time - T0).total_seconds() / 3600, (c.departure_time - T0).total_seconds() / 3600) for c in calls]


def test_a_stay_split_by_a_silence_at_the_berth_is_one_call():
    stay = [iv("at_port", 0, 6), iv("out_of_range", 6, 52), iv("at_port", 52, 53), iv("in_transit_laden", 53, None)]

    assert _hours(_calls(stay)) == [(0, 53)]


def test_a_ship_that_fell_silent_elsewhere_has_left():
    visits = [
        iv("at_port", 0, 6), iv("in_transit_ballast", 6, 8), iv("dark", 8, 52, AT_SEA), iv("at_port", 52, 60),
        iv("in_transit_laden", 60, None),
    ]

    assert _hours(_calls(visits)) == [(0, 6), (52, 60)]


def test_a_silence_of_more_than_four_days_ends_the_call():
    visits = [iv("at_port", 0, 6), iv("out_of_range", 6, 110), iv("at_port", 110, 120), iv("in_transit_laden", 120, None)]

    assert _hours(_calls(visits)) == [(0, 6), (110, 120)]


def test_a_call_waits_while_the_ship_is_silent_at_the_berth_but_not_for_ever():
    stay = [iv("at_port", 0, 6), iv("out_of_range", 6, None)]

    assert _calls(stay, now_h=50) == []
    assert _hours(_calls(stay, now_h=103)) == [(0, 6)]


def test_a_trip_that_was_heard_is_not_joined_even_if_the_silence_began_at_the_berth():
    visits = [
        iv("at_port", 0, 20), iv("out_of_range", 20, 24), iv("in_transit_laden", 24, 30, AT_SEA),
        iv("idle_drifting", 30, 50, AT_SEA), iv("in_transit_ballast", 50, 58, AT_SEA), iv("at_port", 58, 80),
        iv("in_transit_laden", 80, None),
    ]

    assert _hours(_calls(visits)) == [(0, 20), (58, 80)]


def test_a_split_stay_is_one_berthing_too():
    stay = [iv("at_port", 0, 6), iv("out_of_range", 6, 52), iv("at_port", 52, 53), iv("in_transit_laden", 53, None)]

    assert len(find_berthings(stay)) == 1


ENTRANCE = (27.80, -97.40)  # About 9 km from the berth, where the ship entered the port


def test_a_call_is_held_where_the_ship_fell_silent_not_where_she_entered_the_port():
    stay = [iv("at_port", 0, 6, ENTRANCE), iv("out_of_range", 6, None)]

    assert _calls(stay, now_h=50) == []
