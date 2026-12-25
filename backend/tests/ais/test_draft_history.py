"""A ship's own empty and full drafts count only when they can be trusted."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.draft_history import _own_drafts
from app.services.vessel_state_classifier import determine_cargo_status
from app.services.voyage_profile import build_profile
from app.utils.cargo import CRUDE_BARRELS_PER_TONNE, draft_range, estimate_cargo_on_board, fits_full_load
from app.utils.draft_evidence import DraftSighting, full_draft, trusted_extremes

T0 = datetime(2026, 12, 10, tzinfo=timezone.utc)


def seen(draft, start_h, hours, reports=10):
    start = T0 + timedelta(hours=start_h)
    return DraftSighting(draft, start, start + timedelta(hours=hours), reports)


def test_a_short_typing_error_is_no_extreme():
    voyage = [seen(12.7, 0, 100), seen(15.9, 101, 2), seen(12.7, 104, 100), seen(7.5, 250, 60), seen(4.2, 311, 1)]
    assert trusted_extremes(voyage) == (7.5, 12.7)


def test_an_error_adds_nothing_but_its_own_time_to_the_next_draft():
    assert trusted_extremes([seen(15.9, 0, 5), seen(12.7, 6, 7), seen(12.0, 14, 50)]) == (12.0, 12.7)


def test_too_little_evidence_gives_nothing():
    assert trusted_extremes([]) == (None, None)
    assert trusted_extremes([seen(12.7, 0, 90, reports=2)]) == (None, None)


def test_a_silence_counts_only_between_equal_drafts():
    one = 1 / 60
    same = [seen(12.7, day * 24, one, reports=1) for day in range(3)]
    assert trusted_extremes(same) == (12.7, 12.7)
    changed = [seen(12.7, 0, one, reports=2), seen(8.0, 24, one, reports=2), seen(12.7, 48, one, reports=2)]
    assert trusted_extremes(changed) == (None, None)


@pytest.mark.parametrize(
    "own, registered, expected",
    [
        (None, None, None),
        (14.5, None, 14.5),
        (11.0, None, None),  # deepest seen, but far from full for a ship this long
        (11.0, 13.3, 13.3),
        (13.5, 13.3, 13.3),
        (14.5, 13.3, 14.5),  # the ship itself shows that the register is wrong
        (None, 13.3, 13.3),
    ],
)
def test_full_draft(own, registered, expected):
    assert full_draft(own, registered, typical=14.9) == expected


def test_each_side_is_judged_alone():
    aframax = dict(length_m=244.0, beam_m=42.0)
    both = draft_range(7.5, 14.5, **aframax)
    assert (both.empty, both.full, both.basis) == (7.5, 14.5, "vessel_history")
    only_loaded = draft_range(12.7, 13.8, **aframax)
    assert (only_loaded.empty, only_loaded.full, only_loaded.basis) == (7.0, 13.8, "mixed")
    never_full = draft_range(7.5, None, **aframax)
    assert (never_full.empty, never_full.full, never_full.basis) == (7.5, 14.9, "mixed")
    assert draft_range(3.0, 19.0, **aframax).basis == "class_drafts"  # neither can be true
    assert draft_range(7.5, 14.5, None, None) is None


def test_ship_never_seen_full_is_measured_against_the_typical_full_draft():
    kwargs = dict(length_m=244.0, beam_m=42.0, dwt=105_000.0)
    estimate = estimate_cargo_on_board(11.0, min_draft=7.5, max_draft=None, **kwargs)
    assert estimate.fill_fraction < 0.5 and estimate.basis == "mixed"
    assert (estimate.high - estimate.low) / estimate.barrels == pytest.approx(0.4, rel=1e-3)


def test_loaded_ship_loses_only_the_weight_of_the_water_it_no_longer_pushes_aside():
    vlcc = dict(min_draft=10.0, max_draft=22.5, length_m=333.0, beam_m=60.0, dwt=300_000.0)
    full = estimate_cargo_on_board(22.5, assume_laden=True, **vlcc)
    higher = estimate_cargo_on_board(20.5, assume_laden=True, **vlcc)
    lost_tonnes = (full.barrels - higher.barrels) / CRUDE_BARRELS_PER_TONNE
    assert lost_tonnes == pytest.approx(2.0 * 333 * 60 * 0.9 * 1.025, rel=0.01)
    assert estimate_cargo_on_board(20.5, **vlcc).barrels < higher.barrels  # Perhaps ballast water


def test_a_ship_seen_only_loaded_is_not_called_empty():
    assert determine_cargo_status(13.0, 12.7, 13.8, None, length_m=244.0) == "laden"


def test_own_range_settles_a_draft_that_is_ambiguous_for_the_size():
    assert determine_cargo_status(11.8, None, None, None, length_m=244.0) == "unknown"
    assert determine_cargo_status(11.8, 6.5, 14.0, None, length_m=244.0) == "laden"


def test_registered_draught_must_fit_the_deadweight():
    assert fits_full_load(14.9, 105_559, 244.0, 42.0)
    assert not fits_full_load(8.1, 105_559, 244.0, 42.0)  # read from AIS on an empty voyage
    assert not fits_full_load(6855.0, 7_701, 123.0, 17.0)  # not in metres


def _record(mmsi, **extra):
    return SimpleNamespace(**{"mmsi": mmsi, "length": 244.0, "beam": 42.0, "registered_draft": None, **extra})


def _row(draft, when, hours=20):
    return SimpleNamespace(draft=draft, first_seen=when, last_seen=when + timedelta(hours=hours), reports=20)


def test_old_mmsi_and_old_divided_drafts_count():
    reported = {1: [_row(1.45, datetime(2026, 11, 28, tzinfo=timezone.utc))], 2: [_row(7.5, T0)]}
    assert _own_drafts([_record(1), _record(2)], reported) == (7.5, 14.5, 14.5)


def test_chart_shows_old_drafts_in_metres():
    fix = SimpleNamespace(
        time=datetime(2026, 11, 29, tzinfo=timezone.utc), latitude=30.0, longitude=-40.0, speed=12.6, draft=1.27
    )
    assert build_profile([fix], [], None, None, 244.0)[0]["draft_m"] == 12.7


def test_deepest_draft_is_kept_for_a_ship_never_seen_full():
    """The rule that tells LNG carriers from oil tankers needs it."""
    suezmax = _record(1, length=285.0, beam=46.0)
    assert _own_drafts([suezmax], {1: [_row(14.2, T0)]}) == (14.2, None, 14.2)
