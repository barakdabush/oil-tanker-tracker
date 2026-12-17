from datetime import datetime, timedelta, timezone

from app.statements.anomalies import (
    StatementPoint,
    detect_all,
    detect_bursts,
    detect_new_targets,
    detect_stance_flips,
)

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def P(i, speaker, target, hours, stance, topic="military"):
    return StatementPoint(i, speaker, target, topic, T0 + timedelta(hours=hours), stance)


def test_hostile_then_conciliatory_within_window_is_a_flip():
    pts = [P(1, "trump", "iran", 0, -0.8), P(2, "trump", "iran", 48, 0.7, "diplomacy")]
    [a] = detect_stance_flips(pts)
    assert a.kind == "stance_flip" and (a.before_id, a.after_id) == (1, 2)
    assert a.stance_delta == 1.5
    assert "hostile" in a.description and "conciliatory" in a.description


def test_flip_outside_window_or_weak_stance_is_ignored():
    assert detect_stance_flips([P(1, "trump", "iran", 0, -0.8), P(2, "trump", "iran", 24 * 30, 0.8)]) == []
    assert detect_stance_flips([P(1, "trump", "iran", 0, -0.8), P(2, "trump", "iran", 5, 0.1)]) == []


def test_weak_statements_between_do_not_hide_a_flip():
    pts = [P(1, "a", "b", 0, -0.6), P(2, "a", "b", 10, 0.05), P(3, "a", "b", 20, 0.6)]
    [a] = detect_stance_flips(pts)
    assert (a.before_id, a.after_id) == (1, 3)


def test_flips_are_per_speaker_target_pair():
    pts = [P(1, "a", "b", 0, -0.8), P(2, "a", "c", 5, 0.8), P(3, "x", "b", 6, 0.8)]
    assert detect_stance_flips(pts) == []


def test_faster_flip_is_more_severe():
    fast = detect_stance_flips([P(1, "a", "b", 0, -0.8), P(2, "a", "b", 8, 0.8)])[0]
    slow = detect_stance_flips([P(1, "a", "b", 0, -0.8), P(2, "a", "b", 24 * 12, 0.8)])[0]
    assert fast.severity > slow.severity


def test_new_target_needs_track_record():
    pts = [P(i, "a", "b", 24 * 10 * i, 0.0) for i in range(5)] + [P(9, "a", "z", 24 * 50, -0.5)]
    [a] = detect_new_targets(pts)
    assert (a.target, a.after_id) == ("z", 9)
    assert detect_new_targets([P(1, "a", "b", 0, 0), P(2, "a", "z", 1, 0)]) == []
    # enough statements but all in the first days of the data: no baseline yet
    assert detect_new_targets([P(i, "a", "b", i, 0.0) for i in range(5)] + [P(9, "a", "z", 10, -0.5)]) == []


def test_same_news_cycle_rewording_is_not_a_flip():
    assert detect_stance_flips([P(1, "a", "b", 0, -0.8), P(2, "a", "b", 2, 0.8)]) == []


def test_one_flip_per_pair_per_cooldown():
    pts = [P(1, "a", "b", 0, -0.8), P(2, "a", "b", 10, 0.8), P(3, "a", "b", 20, -0.8), P(4, "a", "b", 30, 0.8)]
    assert [a.after_id for a in detect_stance_flips(pts)] == [2]


def test_burst_against_baseline():
    now = T0 + timedelta(days=31)
    baseline = [P(i, "s", "iran", 24 * i, 0.0) for i in range(0, 30, 10)]  # ~0.1/day
    recent = [P(100 + i, f"s{i}", "iran", 24 * 30 + 12 + i, -0.5) for i in range(4)]
    [a] = detect_bursts(baseline + recent, now=now)
    assert a.target == "iran" and a.kind == "burst"
    assert detect_bursts(baseline, now=now) == []


def test_detect_all_filters_by_since_and_sorts_by_severity():
    pts = [P(1, "a", "b", 0, -0.9), P(2, "a", "b", 7, 0.9), P(3, "c", "d", 0, -0.4), P(4, "c", "d", 200, 0.5)]
    out = detect_all(pts, now=T0 + timedelta(days=10), since=T0)
    assert [a.after_id for a in out] == [2, 4]
    assert detect_all(pts, now=T0 + timedelta(days=10), since=T0 + timedelta(days=9)) == []
