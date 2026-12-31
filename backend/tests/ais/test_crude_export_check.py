"""Our US crude exports against the official weekly figure."""

from datetime import date, timedelta

from app.utils.crude_export_check import CrudeCall, compare

FRIDAY = date(2026, 12, 18)
SATURDAY = FRIDAY - timedelta(days=6)
WEEK = {SATURDAY + timedelta(days=n): "ok" for n in range(7)}


def _check(calls, coverage=WEEK, since=SATURDAY):
    return compare(calls, {FRIDAY: 4000.0}, coverage, since, ["Corpus Christi", "Valdez"])


def _call(day, barrels=7_000_000.0, surely_crude=True):
    return CrudeCall(day, "Corpus Christi", barrels, surely_crude)


def test_a_week_runs_from_saturday_to_friday():
    outside = [_call(SATURDAY - timedelta(days=1)), _call(FRIDAY + timedelta(days=1))]
    check = _check([_call(SATURDAY), _call(FRIDAY), *outside])

    assert check.weeks[0].ours_kbd == 2000
    assert check.share_pct == 50
    assert [(port.name, port.ours_kbd) for port in check.ports] == [("Corpus Christi", 2000), ("Valdez", 0)]


def test_ships_of_unknown_type_only_raise_the_upper_figure():
    check = _check([_call(FRIDAY), _call(FRIDAY, surely_crude=False)])

    assert (check.share_pct, check.share_possible_pct) == (25, 50)


def test_a_call_without_a_draft_is_counted_but_not_given_a_cargo():
    week = _check([_call(FRIDAY, barrels=None)]).weeks[0]

    assert (week.ours_kbd, week.loadings, week.unmeasured_calls) == (0, 0, 1)


def test_a_week_in_which_we_were_not_listening_is_unknown_and_not_zero():
    blind_day = {**WEEK, FRIDAY: "blind"}
    no_record = {day: status for day, status in WEEK.items() if day != FRIDAY}
    for check in (_check([], blind_day), _check([], no_record), _check([], since=FRIDAY), _check([], since=None)):
        assert check.weeks[0].ours_kbd is None
        assert check.share_pct is None
        assert check.ports == []
