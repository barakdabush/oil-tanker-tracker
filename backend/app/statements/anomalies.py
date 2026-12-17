"""Anomaly detection over who-said-what statements. Pure functions (no DB).

Detectors:
- ``stance_flip``: X said something hostile about Y, then something conciliatory (or the
  reverse) within ``window_days``. The classic "X said Z and then T".
- ``new_target``: an actor with a track record suddenly talks about someone they never
  mentioned before.
- ``burst``: far more statements about a target in the last 24h than its daily baseline.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional


@dataclass(frozen=True)
class StatementPoint:
    id: int
    speaker: str
    target: Optional[str]
    topic: str
    said_at: datetime
    stance: float
    quote: str = ""


@dataclass
class Anomaly:
    kind: str  # stance_flip | new_target | burst
    speaker: Optional[str]
    target: Optional[str]
    detected_at: datetime
    severity: float  # 0..1
    description: str
    statement_ids: list[int] = field(default_factory=list)
    before_id: Optional[int] = None
    after_id: Optional[int] = None
    stance_delta: Optional[float] = None
    topic: Optional[str] = None


def _stance_word(stance: float) -> str:
    return "hostile" if stance < 0 else "conciliatory"


def detect_stance_flips(
    points: list[StatementPoint],
    window_days: float = 14.0,
    min_abs_stance: float = 0.3,
    min_delta: float = 0.8,
    min_gap_hours: float = 6.0,
    cooldown_days: float = 3.0,
) -> list[Anomaly]:
    """A clear stance on (speaker, target) followed by a clear opposite stance within the window.

    Reversals within ``min_gap_hours`` are ignored: those are usually two outlets wording the
    same remark differently, not a change of mind. A pair reports at most one flip per
    ``cooldown_days``, so a busy week shows the turn once instead of at every headline."""
    groups: dict[tuple[str, str], list[StatementPoint]] = defaultdict(list)
    for p in points:
        if p.target:
            groups[(p.speaker, p.target)].append(p)

    window = timedelta(days=window_days)
    out: list[Anomaly] = []
    for (speaker, target), pts in groups.items():
        pts.sort(key=lambda p: p.said_at)
        last_strong: Optional[StatementPoint] = None
        last_flip: Optional[datetime] = None
        for p in pts:
            if abs(p.stance) < min_abs_stance:
                continue
            prev = last_strong
            last_strong = p
            if prev is None or (prev.stance > 0) == (p.stance > 0):
                continue
            dt = p.said_at - prev.said_at
            delta = p.stance - prev.stance
            if dt > window or abs(delta) < min_delta or dt < timedelta(hours=min_gap_hours):
                continue
            if last_flip is not None and p.said_at - last_flip < timedelta(days=cooldown_days):
                continue
            last_flip = p.said_at
            speed = 1.0 - 0.5 * (dt / window)  # faster reversals are more striking
            same_topic = 1.0 if p.topic == prev.topic else 0.85
            severity = round(min(1.0, abs(delta) / 2.0) * speed * same_topic, 3)
            hours = dt.total_seconds() / 3600
            gap = f"{hours:.0f}h" if hours < 48 else f"{hours / 24:.0f}d"
            out.append(
                Anomaly(
                    kind="stance_flip",
                    speaker=speaker,
                    target=target,
                    detected_at=p.said_at,
                    severity=severity,
                    description=(
                        f"Turned from {_stance_word(prev.stance)} ({prev.stance:+.2f}) to "
                        f"{_stance_word(p.stance)} ({p.stance:+.2f}) within {gap}"
                    ),
                    statement_ids=[prev.id, p.id],
                    before_id=prev.id,
                    after_id=p.id,
                    stance_delta=round(delta, 3),
                    topic=p.topic,
                )
            )
    return out


def detect_new_targets(points: list[StatementPoint], min_history: int = 5, min_history_days: float = 30.0) -> list[Anomaly]:
    """First statement by X about Y after X already made ``min_history`` statements about others
    over at least ``min_history_days`` (otherwise everyone is "new" at the start of the data)."""
    by_speaker: dict[str, list[StatementPoint]] = defaultdict(list)
    for p in points:
        by_speaker[p.speaker].append(p)

    out: list[Anomaly] = []
    for speaker, pts in by_speaker.items():
        pts.sort(key=lambda p: p.said_at)
        seen: set[str] = set()
        for i, p in enumerate(pts):
            if p.target and p.target not in seen:
                if i >= min_history and p.said_at - pts[0].said_at >= timedelta(days=min_history_days):
                    out.append(
                        Anomaly(
                            kind="new_target",
                            speaker=speaker,
                            target=p.target,
                            detected_at=p.said_at,
                            severity=round(min(0.7, 0.3 + 0.02 * i), 3),
                            description=f"First statement about this target after {i} earlier statements",
                            statement_ids=[p.id],
                            after_id=p.id,
                            topic=p.topic,
                        )
                    )
                seen.add(p.target)
    return out


def detect_bursts(
    points: list[StatementPoint],
    now: datetime,
    window_hours: float = 24.0,
    baseline_days: float = 30.0,
    min_count: int = 3,
    min_ratio: float = 3.0,
) -> list[Anomaly]:
    """Targets talked about far more in the last ``window_hours`` than their daily baseline."""
    win_start = now - timedelta(hours=window_hours)
    base_start = win_start - timedelta(days=baseline_days)
    recent: dict[str, list[StatementPoint]] = defaultdict(list)
    baseline: dict[str, int] = defaultdict(int)
    for p in points:
        if not p.target or p.said_at > now:
            continue
        if p.said_at >= win_start:
            recent[p.target].append(p)
        elif p.said_at >= base_start:
            baseline[p.target] += 1

    per_window = window_hours / 24.0
    out: list[Anomaly] = []
    for target, pts in recent.items():
        expected = baseline[target] / baseline_days * per_window
        count = len(pts)
        ratio = count / max(expected, 0.5)
        if count < min_count or ratio < min_ratio:
            continue
        speakers = sorted({p.speaker for p in pts})
        out.append(
            Anomaly(
                kind="burst",
                speaker=None,
                target=target,
                detected_at=max(p.said_at for p in pts),
                severity=round(min(1.0, 0.3 + 0.1 * ratio), 3),
                description=(
                    f"{count} statements in {window_hours:.0f}h from {len(speakers)} speaker(s) "
                    f"vs ~{expected:.1f} usual"
                ),
                statement_ids=[p.id for p in sorted(pts, key=lambda p: p.said_at)][-20:],
            )
        )
    return out


def detect_all(
    points: list[StatementPoint],
    now: datetime,
    since: datetime,
    window_days: float = 14.0,
) -> list[Anomaly]:
    """Run every detector and keep anomalies detected at or after ``since``, most severe first."""
    found = (
        detect_stance_flips(points, window_days=window_days)
        + detect_new_targets(points)
        + detect_bursts(points, now=now)
    )
    found = [a for a in found if a.detected_at >= since]
    found.sort(key=lambda a: (a.severity, a.detected_at), reverse=True)
    return found
