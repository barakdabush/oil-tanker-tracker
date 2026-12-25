"""Physics of barrel estimates: draft-change volume and fill fraction between empty and full drafts."""

import pytest

from app.config import settings
from app.utils.cargo import (
    BARRELS_PER_M3,
    CRUDE_DENSITY_T_PER_M3,
    PRODUCT_DENSITY_T_PER_M3,
    SEAWATER_DENSITY_T_PER_M3,
    estimate_cargo_on_board,
    estimate_cargo_volume,
    estimate_laden_barrels_from_dwt,
)


def test_draft_change_volume_converts_seawater_weight_to_lighter_oil():
    seawater_m3 = 250.0 * 44.0 * 2.0 * settings.BLOCK_COEFFICIENT
    expected = seawater_m3 * SEAWATER_DENSITY_T_PER_M3 / CRUDE_DENSITY_T_PER_M3 * BARRELS_PER_M3
    assert estimate_cargo_volume(250.0, 44.0, 2.0) == round(expected, 0)
    # Same weight of oil fills ~19% more barrels than the displaced seawater would.
    assert estimate_cargo_volume(250.0, 44.0, 2.0) > seawater_m3 * BARRELS_PER_M3 * 1.18


def test_draft_change_volume_uses_product_density_for_small_tankers():
    seawater_m3 = 180.0 * 32.0 * 1.5 * settings.BLOCK_COEFFICIENT
    expected = seawater_m3 * SEAWATER_DENSITY_T_PER_M3 / PRODUCT_DENSITY_T_PER_M3 * BARRELS_PER_M3
    assert estimate_cargo_volume(180.0, 32.0, -1.5) == round(expected, 0)


def test_fill_fraction_from_own_draft_history():
    est = estimate_cargo_on_board(
        15.5, own_empty_draft=10.5, own_full_draft=20.5, length_m=330.0, beam_m=60.0, dwt=300_000.0,
    )
    capacity = estimate_laden_barrels_from_dwt(300_000.0)
    assert est.basis == "vessel_history"
    assert est.fill_fraction == pytest.approx(0.5)
    assert est.barrels == round(capacity * 0.5, 0)
    assert est.low < est.barrels < est.high <= capacity


def test_fill_fraction_falls_back_to_class_drafts_without_laden_history():
    # Own history never reached a laden draft -> use typical VLCC drafts (10.0..22.5m).
    est = estimate_cargo_on_board(
        16.25, own_empty_draft=None, own_full_draft=11.0, length_m=330.0, beam_m=60.0, dwt=300_000.0,
    )
    assert est.basis == "class_drafts"
    assert est.fill_fraction == pytest.approx(0.5)


def test_fill_fraction_is_clipped_to_empty_and_full():
    kwargs = dict(own_empty_draft=10.5, own_full_draft=20.5, length_m=330.0, beam_m=60.0, dwt=300_000.0)
    assert estimate_cargo_on_board(22.5, **kwargs).fill_fraction == 1.0
    assert estimate_cargo_on_board(8.0, **kwargs).barrels == 0.0


def test_no_draft_counts_a_laden_ship_as_full_with_wide_range():
    est = estimate_cargo_on_board(
        None, own_empty_draft=None, own_full_draft=None, length_m=330.0, beam_m=60.0, dwt=None, assume_laden=True,
    )
    assert est.basis == "full_load"
    assert est.fill_fraction == 1.0
    assert est.high == est.barrels  # cannot carry more than full
    assert est.low == pytest.approx(est.barrels * 0.65, rel=1e-3)


def test_no_draft_and_not_known_laden_gives_no_estimate():
    assert estimate_cargo_on_board(
        None, own_empty_draft=None, own_full_draft=None, length_m=330.0, beam_m=60.0, dwt=300_000.0,
    ) is None
    assert estimate_cargo_on_board(
        15.0, own_empty_draft=None, own_full_draft=None, length_m=None, beam_m=None, dwt=None, assume_laden=True,
    ) is None
