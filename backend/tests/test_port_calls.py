"""Port calls from vessel state intervals, and cargo outcome from drafts in and out."""

from datetime import datetime, timedelta, timezone

from app.utils.port_calls import (
    LOADING,
    NO_CHANGE,
    NO_DRAFT,
    UNLOADING,
    StateInterval,
    classify_call_cargo,
    find_berthings,
    group_port_calls,
)

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=5)


def iv(state, port, start_h, end_h):
    return StateInterval(
        state, port, T0 + timedelta(hours=start_h), None if end_h is None else T0 + timedelta(hours=end_h)
    )


def test_anchorage_wait_then_berth_then_sailing_is_one_call():
    calls = group_port_calls(
        [
            iv("underway", None, -10, 0),
            iv("anchored_waiting", 7, 0, 20),
            iv("at_port", 7, 20, 44),
            iv("underway", None, 44, None),
        ],
        NOW,
    )
    assert len(calls) == 1
    c = calls[0]
    assert (c.port_id, c.arrival_time, c.berth_start, c.departure_time) == (
        7, T0, T0 + timedelta(hours=20), T0 + timedelta(hours=44),
    )


def test_short_berth_shift_is_merged_but_a_long_absence_splits_calls():
    shift = group_port_calls(
        [iv("at_port", 7, 0, 10), iv("underway", None, 10, 11), iv("at_port", 7, 11, 30), iv("underway", None, 30, None)],
        NOW,
    )
    assert len(shift) == 1 and shift[0].departure_time == T0 + timedelta(hours=30)

    two_visits = group_port_calls(
        [iv("at_port", 7, 0, 10), iv("underway", None, 10, 20), iv("at_port", 7, 20, 30), iv("underway", None, 30, None)],
        NOW,
    )
    assert [c.arrival_time for c in two_visits] == [T0, T0 + timedelta(hours=20)]


def test_moving_to_another_port_ends_the_call():
    calls = group_port_calls(
        [iv("at_port", 7, 0, 10), iv("at_port", 9, 10, 30), iv("underway", None, 30, None)], NOW
    )
    assert [(c.port_id, c.departure_time) for c in calls] == [
        (7, T0 + timedelta(hours=10)),
        (9, T0 + timedelta(hours=30)),
    ]


def test_anchorage_only_stay_is_not_a_call():
    assert group_port_calls([iv("anchored_waiting", 7, 0, 30), iv("underway", None, 30, None)], NOW) == []


def test_unfinished_calls_are_left_for_later():
    # Still berthed
    assert group_port_calls([iv("at_port", 7, 0, None)], NOW) == []
    # Left only 1h ago: a short break that may still end back at this port
    just_left = NOW - timedelta(hours=1)
    assert group_port_calls(
        [StateInterval("at_port", 7, T0, just_left), StateInterval("underway", None, just_left, None)], NOW
    ) == []
    # Left 4h ago: gone, but the draft may still be updated (settle time is 6h)
    left = NOW - timedelta(hours=4)
    assert group_port_calls(
        [StateInterval("at_port", 7, T0, left), StateInterval("underway", None, left, None)], NOW
    ) == []
    left = NOW - timedelta(hours=7)
    assert len(group_port_calls(
        [StateInterval("at_port", 7, T0, left), StateInterval("underway", None, left, None)], NOW
    )) == 1


def test_cargo_outcome_from_drafts():
    assert classify_call_cargo(9.0, 15.0, 0.5) == LOADING
    assert classify_call_cargo(15.0, 9.0, 0.5) == UNLOADING
    assert classify_call_cargo(12.0, 12.3, 0.5) == NO_CHANGE
    assert classify_call_cargo(None, 12.0, 0.5) == NO_DRAFT
    assert classify_call_cargo(12.0, None, 0.5) == NO_DRAFT


# --- Finished waits: one berthing per call, wait = arrival to first berth ---


def test_berthing_wait_runs_from_arrival_to_first_berth():
    [b] = find_berthings(
        [
            iv("underway", None, -10, 0),
            iv("anchored_waiting", 7, 0, 20),
            iv("at_port", 7, 20, 44),
            iv("underway", None, 44, None),
        ]
    )
    assert (b.port_id, b.arrival_time, b.berth_start) == (7, T0, T0 + timedelta(hours=20))
    assert b.wait_hours == 20.0 and b.arrival_known


def test_berthing_is_known_before_departure():
    [b] = find_berthings([iv("underway", None, -5, 0), iv("anchored_waiting", 7, 0, 30), iv("at_port", 7, 30, None)])
    assert b.wait_hours == 30.0


def test_short_breaks_do_not_restart_the_wait_and_shifts_do_not_count_twice():
    berthings = find_berthings(
        [
            iv("underway", None, -5, 0),
            iv("anchored_waiting", 7, 0, 10),
            iv("idle_drifting", None, 10, 11),  # speed blip at anchor
            iv("anchored_waiting", 7, 11, 25),
            iv("dark", None, 25, 27),  # short AIS gap
            iv("anchored_waiting", 7, 27, 40),
            iv("at_port", 7, 40, 50),
            iv("anchored_waiting", 7, 50, 52),  # shift off the berth and back
            iv("at_port", 7, 52, 70),
            iv("underway", None, 70, None),
        ]
    )
    assert len(berthings) == 1
    assert berthings[0].wait_hours == 40.0


def test_long_absence_splits_calls_and_direct_berthing_waits_zero():
    berthings = find_berthings(
        [
            iv("underway", None, -5, 0),
            iv("anchored_waiting", 7, 0, 6),
            iv("at_port", 7, 6, 20),
            iv("underway", None, 20, 40),
            iv("at_port", 7, 40, 60),
            iv("underway", None, 60, None),
        ]
    )
    assert [b.wait_hours for b in berthings] == [6.0, 0.0]


def test_anchoring_at_one_port_then_berthing_at_another_is_a_new_call():
    [b] = find_berthings(
        [iv("underway", None, -5, 0), iv("anchored_waiting", 7, 0, 10), iv("at_port", 9, 10, 20)]
    )
    assert (b.port_id, b.wait_hours) == (9, 0.0)


def test_ship_that_never_berths_has_no_berthing():
    assert find_berthings([iv("underway", None, -5, 0), iv("anchored_waiting", 7, 0, 100), iv("underway", None, 100, None)]) == []


def test_arrival_after_ais_silence_or_at_start_of_history_is_unknown():
    after_dark = find_berthings([iv("dark", None, -30, 0), iv("anchored_waiting", 7, 0, 5), iv("at_port", 7, 5, None)])
    no_history = find_berthings([iv("anchored_waiting", 7, 0, 5), iv("at_port", 7, 5, None)])
    assert not after_dark[0].arrival_known
    assert not no_history[0].arrival_known
