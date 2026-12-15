import math

import numpy as np

from app.services.forecast_backtest_metrics import (
    Sample,
    binomial_p_value_gt_half,
    diebold_mariano,
    score_forecasts,
    spearman_ic,
)


def test_zero_forecast_matches_random_walk_exactly():
    samples = [Sample(0.0, a) for a in (1.0, -2.0, 0.5, 3.0, -1.0)]
    score = score_forecasts(samples)
    assert score.mae_pct == score.rw_mae_pct
    assert score.mae_skill_vs_rw_pct == 0.0
    assert score.directional_n == 0 and score.hit_rate_pct is None


def test_perfect_forecast_has_full_skill_and_perfect_direction():
    actuals = [1.0, -2.0, 0.5, 3.0, -1.0, 2.0, -0.7, 1.5, -2.2, 0.9]
    score = score_forecasts([Sample(a, a) for a in actuals])
    assert score.mae_pct == 0.0
    assert score.mae_skill_vs_rw_pct == 100.0
    assert score.hit_rate_pct == 100.0
    assert score.spearman_ic == 1.0
    assert score.dm_p_value is not None and score.dm_p_value < 0.01


def test_anti_forecast_is_worse_than_random_walk():
    actuals = [1.0, -2.0, 0.5, 3.0, -1.0, 2.0, -0.7, 1.5, -2.2, 0.9]
    score = score_forecasts([Sample(-a, a) for a in actuals])
    assert score.mae_skill_vs_rw_pct < 0
    assert score.hit_rate_pct == 0.0
    assert score.spearman_ic == -1.0
    assert score.dm_stat < 0


def test_neutral_predictions_excluded_from_direction():
    score = score_forecasts([Sample(0.1, 1.0), Sample(1.0, 2.0), Sample(-1.0, 1.0)])
    assert score.directional_n == 2 and score.hit_rate_pct == 50.0


def test_band_coverage():
    s = [Sample(0, 1, -2, 2), Sample(0, 5, -2, 2), Sample(0, -1, -2, 2), Sample(0, 0, -2, 2)]
    assert score_forecasts(s).band_coverage_pct == 75.0


def test_binomial_p_value_known_values():
    assert math.isclose(binomial_p_value_gt_half(10, 10), 1 / 1024)
    assert math.isclose(binomial_p_value_gt_half(5, 10), 0.623046875)
    assert binomial_p_value_gt_half(0, 0) is None


def test_spearman_handles_ties_and_constants():
    assert spearman_ic([1, 1, 1, 1], [1, 2, 3, 4]) is None
    assert spearman_ic([1, 2], [1, 2]) is None
    assert math.isclose(spearman_ic([1, 2, 2, 3], [1, 2, 3, 4]), 0.9486832980505138)


def test_dm_hac_widens_for_autocorrelated_differentials():
    rng = np.random.default_rng(0)
    noise = rng.normal(size=400)
    d = np.convolve(noise, np.ones(5) / 5, mode="same") + 0.05  # autocorrelated, small positive mean
    base, model = d + 1.0, np.full_like(d, 1.0)
    _, p_naive = diebold_mariano(base, model, hac_lag=0)
    _, p_hac = diebold_mariano(base, model, hac_lag=4)
    assert p_hac > p_naive


def test_dm_returns_none_when_too_few_or_degenerate():
    assert diebold_mariano([1.0] * 5, [0.5] * 5) == (None, None)
    assert diebold_mariano([1.0] * 20, [1.0] * 20) == (None, None)


def test_empty_samples():
    assert score_forecasts([]).n == 0
