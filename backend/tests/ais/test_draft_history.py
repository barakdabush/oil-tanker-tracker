"""A ship's own empty and full drafts count only when they can be trusted."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import draft_history
from app.services.chokepoint_monitor import _resolve_transit_cargo
from app.services.draft_history import _own_drafts
from app.services.vessel_state_classifier import determine_cargo_status
from app.utils.cargo import (
    CRUDE_BARRELS_PER_TONNE,
    draft_range,
    estimate_cargo_on_board,
    estimate_cargo_weight,
    fits_full_load,
)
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
    estimate = estimate_cargo_on_board(11.0, own_empty_draft=7.5, own_full_draft=None, **kwargs)
    assert estimate.fill_fraction < 0.5 and estimate.basis == "mixed"
    assert (estimate.high - estimate.low) / estimate.barrels == pytest.approx(0.4, rel=1e-3)


def test_loaded_ship_loses_only_the_weight_of_the_water_it_no_longer_pushes_aside():
    vlcc = dict(own_empty_draft=10.0, own_full_draft=22.5, length_m=333.0, beam_m=60.0, dwt=300_000.0)
    full = estimate_cargo_on_board(22.5, assume_laden=True, **vlcc)
    higher = estimate_cargo_on_board(20.5, assume_laden=True, **vlcc)
    lost_tonnes = (full.barrels - higher.barrels) / CRUDE_BARRELS_PER_TONNE
    assert lost_tonnes == pytest.approx(2.0 * 333 * 60 * 0.9 * 1.025, rel=0.01)
    assert estimate_cargo_on_board(20.5, **vlcc).barrels < higher.barrels  # Perhaps ballast water


def test_laden_ship_as_high_as_an_empty_one_is_weighed_with_doubt():
    aframax = dict(own_empty_draft=7.5, own_full_draft=14.5, length_m=244.0, beam_m=42.0, dwt=105_000.0)
    doubt = estimate_cargo_on_board(8.3, assume_laden=True, **aframax)
    assert doubt.basis == "laden_in_doubt" and doubt.low == 0 < doubt.barrels < doubt.high
    loaded = estimate_cargo_on_board(11.0, assume_laden=True, **aframax)
    assert loaded.basis == "vessel_history" and loaded.barrels > doubt.high
    weight = estimate_cargo_weight(8.3, cargo_status="laden", dwt_source="registry", **aframax)
    assert weight.low == 0 < weight.tonnes < weight.high
    assert estimate_cargo_weight(14.0, cargo_status="ballast", dwt_source="registry", **aframax).tonnes == 0


def test_the_own_drafts_do_not_decide_laden_or_ballast():
    """The status comes from min_draft and max_draft alone, so the new columns cannot move it."""
    ship = SimpleNamespace(
        length=244.0, beam=42.0, dwt=105_000.0, draft=11.0, min_draft=10.8, max_draft=13.8, cargo_status=None,
        own_empty_draft=None, own_full_draft=None,
    )
    status, without = _resolve_transit_cargo(draft_on_entry=13.0, vessel=ship)
    ship.own_empty_draft, ship.own_full_draft = 7.5, 16.0
    assert _resolve_transit_cargo(draft_on_entry=13.0, vessel=ship) == (status, pytest.approx(without, rel=0.3))
    assert status == determine_cargo_status(13.0, 10.8, 13.8, None, length_m=244.0) == "laden"
    assert _resolve_transit_cargo(draft_on_entry=11.0, vessel=ship) == ("ballast", 0.0)


def test_registered_draught_must_fit_the_deadweight():
    assert fits_full_load(14.9, 105_559, 244.0, 42.0)
    assert not fits_full_load(8.1, 105_559, 244.0, 42.0)  # read from AIS on an empty voyage
    assert not fits_full_load(6855.0, 7_701, 123.0, 17.0)  # not in metres


def _record(mmsi, **extra):
    return SimpleNamespace(**{"mmsi": mmsi, "length": 244.0, "beam": 42.0, "registered_draft": None, **extra})


def _row(draft, when, hours=20):
    return SimpleNamespace(draft=draft, first_seen=when, last_seen=when + timedelta(hours=hours), reports=20)


def test_drafts_under_an_old_mmsi_count_and_impossible_ones_do_not():
    before = datetime(2026, 11, 28, tzinfo=timezone.utc)
    reported = {1: [_row(14.5, before), _row(1.45, before + timedelta(days=2))], 2: [_row(7.5, T0)]}
    assert _own_drafts([_record(1), _record(2)], reported) == (7.5, 14.5)


@pytest.mark.parametrize("repaired, first_steps", [(False, [draft_history.RETRY_S]), (True, ["run", draft_history.RUN_EVERY_S])])
async def test_no_day_is_summed_up_before_its_drafts_are_repaired(monkeypatch, repaired, first_steps):
    steps = []

    async def is_ready():
        return repaired

    async def run(self):
        steps.append("run")

    async def sleep(seconds):
        steps.append(seconds)
        if len(steps) > len(first_steps):
            raise asyncio.CancelledError

    monkeypatch.setattr(draft_history, "_is_ready", is_ready)
    monkeypatch.setattr(draft_history.DraftHistoryKeeper, "run", run)
    monkeypatch.setattr(draft_history, "asyncio", SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError))
    await draft_history.DraftHistoryKeeper().run_periodic()
    assert steps == [draft_history.STARTUP_DELAY_S, *first_steps]
