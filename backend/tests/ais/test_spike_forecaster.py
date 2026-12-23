"""Tests for the next-session big-move forecaster (base rate + earned adjustments)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

import app.services.spike_forecaster as sf


def _sessions(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _clustered_closes(n: int, seed: int = 0, signal_days: set[int] | None = None) -> list[tuple[date, float]]:
    """GARCH-like returns (big moves cluster); sessions in ``signal_days`` get a large move."""
    rng = np.random.default_rng(seed)
    dates = _sessions(date(2019, 1, 1), n)
    px, var = [80.0], 1.0
    for i in range(1, n):
        var = 0.05 + 0.85 * var + 0.10 * ((np.log(px[-1] / px[-2]) * 100) ** 2 if i > 1 else 1.0)
        r = rng.normal(0, np.sqrt(var))
        if signal_days and i in signal_days:
            r = np.sign(r or 1.0) * (abs(r) + 4.0)
        px.append(px[-1] * float(np.exp(r / 100.0)))
    return list(zip(dates, px))


def test_newton_fit_matches_sklearn():
    from sklearn.linear_model import LogisticRegression

    rng = np.random.default_rng(1)
    Z = rng.normal(size=(400, 3))
    y = (rng.random(400) < 1 / (1 + np.exp(-(0.8 * Z[:, 0] - 0.5 * Z[:, 2] - 1.2)))).astype(float)
    coef, intercept = sf._newton_logit(Z, y, C=0.5)
    ref = LogisticRegression(C=0.5, max_iter=2000, tol=1e-10).fit(Z, y.astype(int))
    assert np.allclose(coef, ref.coef_[0], atol=1e-4)
    assert intercept == pytest.approx(float(ref.intercept_[0]), abs=1e-4)


def test_threshold_and_outcome_use_only_the_right_sessions():
    closes = _clustered_closes(300)
    rows = sf.build_rows(closes, {}, {})
    px = np.array([c for _, c in closes])
    abs_ret = np.abs(px[1:] / px[:-1] - 1) * 100  # abs_ret[k] is the move of session k + 1
    first = sf.THRESHOLD_LOOKBACK
    assert rows.as_of[0] == closes[first][0]
    expected_thr = np.quantile(abs_ret[first - sf.THRESHOLD_LOOKBACK : first], sf.BIG_MOVE_QUANTILE)
    assert rows.threshold[0] == pytest.approx(expected_thr)
    assert rows.move[0] == pytest.approx(abs_ret[first])  # the next session's move
    assert rows.y[0] == (1.0 if abs_ret[first] >= expected_thr else 0.0)
    # The usual rate is the share of the window at or above the threshold: 1 in 5.
    assert rows.usual[0] == pytest.approx(0.2, abs=0.01)
    assert sf._predict_row(sf.FittedSet(stage1=None, stage2=None), rows, 0)["climatology"] == rows.usual[0]
    # The newest row is the live one: its outcome is unknown and its target is the next weekday.
    assert np.isnan(rows.y[-1]) and np.isnan(rows.move[-1])
    assert rows.target[-1] == sf.next_weekday(closes[-1][0])


def test_backtest_never_looks_ahead():
    closes = _clustered_closes(700, seed=3)
    k = 650
    changed = closes[:k] + [(d, c * (1.3 if i % 2 else 0.8)) for i, (d, c) in enumerate(closes[k:])]
    a = sf.run_backtest(sf.build_rows(closes, {}, {}), sessions=200, refit_every=10)
    b = sf.run_backtest(sf.build_rows(changed, {}, {}), sessions=200, refit_every=10)
    cutoff = closes[k][0]
    before_a = [r for r in a if r["as_of_date"] < cutoff]
    before_b = [r for r in b if r["as_of_date"] < cutoff]
    assert len(before_a) == len(before_b) > 100
    for ra, rb in zip(before_a, before_b):
        assert ra["as_of_date"] == rb["as_of_date"]
        for m in sf.MODELS:
            assert ra["probs"][m] == pytest.approx(rb["probs"][m])


def _signal_series(closes, spike_sessions, seed=5):
    """A daily series that drops sharply on the signal day (two days before) of each spike session."""
    rng = np.random.default_rng(seed)
    first, last = closes[0][0], closes[-1][0]
    drop_days = {closes[i][0] - timedelta(days=sf.SIGNAL_LAG_DAYS) for i in spike_sessions}
    out, d = {}, first
    while d <= last:
        out[d] = float(rng.normal(100, 3)) - (45.0 if d in drop_days else 0.0)
        d += timedelta(days=1)
    return out


def test_a_real_signal_earns_its_place_and_beats_the_base_rate():
    rng = np.random.default_rng(7)
    spikes = set(int(i) for i in rng.choice(np.arange(260, 900), size=90, replace=False))
    closes = _clustered_closes(900, seed=7, signal_days=spikes)
    daily = {"strait_of_hormuz_transits": _signal_series(closes, spikes)}
    rows = sf.build_rows(closes, daily, {})
    records = sf.run_backtest(rows, sessions=250, refit_every=25)
    used = [a for r in records for a in r["adjustments"]]
    assert used.count("surprise_strait_of_hormuz_transits") >= 0.9 * len(records)
    score = sf.score_records(records)
    assert score["brier"]["stage2"] < score["brier"]["stage1"]
    assert sf.pick_headline(score) == "stage2"
    fitted = sf.fit_all(rows, len(rows) - 1)
    t = next(i for i in range(len(rows) - 1, 0, -1) if rows.as_of[i] < closes[-1][0] and int(i) and rows.y[i] == 1.0
             and rows.cand[i, sf.CANDIDATES.index("surprise_strait_of_hormuz_transits")] < -3)
    effects = {e["feature"]: e["delta_pp"] for e in sf.explain_stage2(fitted, rows, t)}
    assert effects["surprise_strait_of_hormuz_transits"] > 10


def test_noise_rarely_earns_a_place():
    closes = _clustered_closes(900, seed=11)
    rng = np.random.default_rng(11)
    first = closes[0][0]
    daily = {
        k: {first + timedelta(days=j): float(rng.normal(50, 5)) for j in range(1400)}
        for k in ("strait_of_hormuz_transits", "dark_vessels_count", "news_event_count_24h", "suez_canal_transits")
    }
    records = sf.run_backtest(sf.build_rows(closes, daily, {}), sessions=250, refit_every=25)
    noise_uses = sum(1 for r in records for a in r["adjustments"] if a.startswith("surprise_"))
    assert noise_uses <= 0.1 * len(records)
    plain = [r for r in records if not r["adjustments"]]
    assert plain and all(r["probs"]["stage2"] == r["probs"]["stage1"] for r in plain)


def test_surprise_needs_a_week_of_history_and_is_clipped():
    d0 = date(2026, 1, 10)
    series = {d0 - timedelta(days=k): 10.0 for k in range(1, 4)}
    series[d0] = 50.0
    assert sf._surprise(series, d0) is None  # only 3 prior days
    series[d0 - timedelta(days=4)] = 10.0
    assert sf._surprise(series, d0) == sf.Z_CLIP


def test_live_log_only_between_the_previous_close_and_the_open():
    friday = date(2026, 12, 18)
    utc = timezone.utc
    # Winter: London is UTC. Monday's session opens 01:00 UTC.
    assert not sf.live_log_due(friday, datetime(2026, 12, 19, 12, tzinfo=utc))  # Saturday
    assert not sf.live_log_due(friday, datetime(2026, 12, 21, 0, 2, tzinfo=utc))  # bars may not be fetched yet
    assert sf.live_log_due(friday, datetime(2026, 12, 21, 0, 30, tzinfo=utc))
    assert not sf.live_log_due(friday, datetime(2026, 12, 21, 0, 58, tzinfo=utc))  # too close to the open
    assert not sf.live_log_due(friday, datetime(2026, 12, 21, 8, 22, tzinfo=utc))  # the session is trading
    # Summer: London is UTC+1, so the window is 23:05-23:55 UTC the evening before.
    thursday = date(2026, 7, 9)
    assert sf.live_log_due(thursday, datetime(2026, 7, 9, 23, 30, tzinfo=utc))
    assert not sf.live_log_due(thursday, datetime(2026, 7, 10, 0, 30, tzinfo=utc))  # already open (01:30 London)
    assert sf.next_weekday(friday) == date(2026, 12, 21)


def test_scores_calibration_and_headline():
    recs = []
    for i, (p1, p2, o) in enumerate([(0.1, 0.05, False), (0.3, 0.6, True), (0.2, 0.1, False), (0.4, 0.8, True)]):
        recs.append({
            "target_date": date(2026, 1, 5) + timedelta(days=i),
            "outcome": o,
            "probs": {"climatology": 0.25, "stage1": p1, "stage2": p2},
        })
    score = sf.score_records(recs)
    assert score["n"] == 4
    assert score["auc"]["stage2"] == 1.0 and score["auc"]["stage1"] == 1.0
    assert score["skill_z"]["stage2"] is not None
    assert score["brier"]["climatology"] == pytest.approx(np.mean([0.0625, 0.5625, 0.0625, 0.5625]))
    assert score["brier"]["stage2"] < score["brier"]["stage1"] < score["brier"]["climatology"]
    assert score["skill_pct"]["stage2"] > score["skill_pct"]["stage1"] > 0
    assert sf.pick_headline(score) == "stage2"
    bins = {b["bin"]: b for b in score["calibration"]["stage2"]}
    assert bins["50–100%"]["n"] == 2 and bins["50–100%"]["observed_pct"] == 100.0
    worse = {"brier": {"stage1": 0.18, "stage2": 0.19}}
    assert sf.pick_headline(worse) == "stage1"


def test_auc_and_skill_z():
    assert sf.auc([0.1, 0.4, 0.4, 0.9], [False, True, False, True]) == pytest.approx(0.875)
    assert sf.auc([0.2, 0.3], [False, False]) is None
    rng = np.random.default_rng(0)
    y = rng.random(400) < 0.25
    good = np.where(y, 0.6, 0.15)
    assert sf.skill_z(good, np.full(400, 0.25), y) > 5
    assert abs(sf.skill_z(np.full(400, 0.25), np.full(400, 0.25), y) or 0.0) == 0.0
