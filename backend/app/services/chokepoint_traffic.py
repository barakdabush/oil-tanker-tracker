"""Tankers per day at every chokepoint, and how that compares with normal. The one place for these numbers.

There are two sources, and they are never added together:
- our own count: ships we heard on one side of the line and then on the other (`chokepoint_passages`).
  It is a minimum, because a ship can pass without being heard.
- IMF PortWatch: a satellite count of all tankers, some days late and without a direction.

A day on which we heard almost no ship near a line is a day without data, not a day without ships.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Mapping, Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chokepoint, ChokepointHearingDaily, ChokepointPassage, PortWatchChokepointDaily
from app.schemas.chokepoint import (
    ChokepointDay,
    ChokepointHistoryResponse,
    ChokepointResponse,
    ChokepointTraffic,
    Last24Hours,
    OwnTraffic,
    PortWatchTraffic,
)
from app.services.passage_history import counted_since
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS
from app.services.ship_records import of_shown_ship
from app.types.chokepoints import OwnCount, TrafficComparison, Verdict
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE

DailyCounts = Mapping[date, Optional[int]]  # None or missing: no data that day

RECENT_DAYS = 7
_MIN_RECENT_DAYS = 5
OWN_NORMAL_DAYS = 28
# On 21 December we started to listen worldwide (AIS_COVERAGE_MODE). Our counts from before are lower because we
# heard less, so they are no normal level to compare with
OWN_NORMAL_SINCE = date(2026, 12, 22)
_OWN_MIN_NORMAL_DAYS = 10
PORTWATCH_NORMAL_DAYS = 365
_PORTWATCH_MIN_NORMAL_DAYS = 60
_FAR_BELOW, _BELOW, _ABOVE = 0.5, 0.7, 1.5
_CHANCE_LIMIT = 2.0  # Standard deviations of a random count
_MIN_TANKERS_HEARD = 5
_HEARD_SHARE = 0.25
_HEARS_A_PART = 0.75
_TOO_SMALL_A_PART = 0.25
_LONG_SILENCE_HOURS = 3.0

UNKNOWN = "unknown"
_NO_OWN_COUNT = OwnCount("none", frozenset(), False)
_STATUS_BY_LEVEL = {"far_below": "low", "below": "low", "normal": "normal", "above": "congested", "unknown": "unknown"}
# Clearly fewer or more ships than normal, the same three levels that the Chokepoints page names (describeUnusual)
UNUSUAL_STATUSES = frozenset(_STATUS_BY_LEVEL[level] for level in ("far_below", "below", "above"))


def compare_with_normal(daily: DailyCounts, last_day: date, normal_days: int, min_normal_days: int) -> TrafficComparison:
    """The average of the 7 days up to ``last_day`` against the median of the days before them.

    Uses nothing from after ``last_day``, so it can be tested on the past.
    """
    recent = _known(daily, last_day, RECENT_DAYS)
    before = _known(daily, last_day - timedelta(days=RECENT_DAYS), normal_days)
    per_day = round(mean(recent), 1) if len(recent) >= _MIN_RECENT_DAYS else None
    normal = float(median(before)) if len(before) >= min_normal_days else None
    return TrafficComparison(per_day, normal, _level(per_day, normal, len(recent)))


def _known(daily: DailyCounts, last_day: date, days: int) -> list[int]:
    counts = (daily.get(last_day - timedelta(days=age)) for age in range(days))
    return [count for count in counts if count is not None]


def _level(per_day: Optional[float], normal: Optional[float], days: int) -> str:
    if per_day is None or not normal:
        return UNKNOWN
    by_chance = _CHANCE_LIMIT * math.sqrt(max(per_day, normal) / days)
    if abs(per_day - normal) <= by_chance:  # A few ships more or less say nothing
        return "normal"
    ratio = per_day / normal
    if ratio <= _FAR_BELOW:
        return "far_below"
    if ratio <= _BELOW:
        return "below"
    return "above" if ratio >= _ABOVE else "normal"


def days_we_heard(tankers_heard: Mapping[date, int]) -> set[date]:
    """The days with enough ships near the line to trust the count of that day."""
    usual = median(tankers_heard.values()) if tankers_heard else 0
    limit = max(_MIN_TANKERS_HEARD, usual * _HEARD_SHARE)
    return {day for day, heard in tankers_heard.items() if heard >= limit}


async def _load_heard_days(db: AsyncSession, since: date) -> dict[int, set[date]]:
    rows = await db.execute(select(ChokepointHearingDaily).where(ChokepointHearingDaily.day >= since))
    heard: dict[int, dict[date, int]] = defaultdict(dict)
    for row in rows.scalars():
        heard[row.chokepoint_id][row.day] = row.tankers_heard
    return {chokepoint_id: days_we_heard(by_day) for chokepoint_id, by_day in heard.items()}


async def _load_own_days(db: AsyncSession, since: date) -> dict[int, dict[date, Counter]]:
    """Per chokepoint and day (UTC): ships "in" and "out"."""
    day = func.date(func.timezone("UTC", ChokepointPassage.passed_at)).label("day")
    rows = await db.execute(
        select(ChokepointPassage.chokepoint_id, day, ChokepointPassage.inward, func.count().label("ships"))
        .where(
            ChokepointPassage.passed_at >= datetime.combine(since, datetime.min.time(), timezone.utc),
            ChokepointPassage.silence_hours <= DAY_KNOWN_MAX_SILENCE_HOURS,
            of_shown_ship(ChokepointPassage.mmsi),
        )
        .group_by(ChokepointPassage.chokepoint_id, day, ChokepointPassage.inward)
    )
    days: dict[int, dict[date, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for r in rows:
        days[r.chokepoint_id][r.day]["in" if r.inward else "out"] += r.ships
    return days


async def _load_portwatch_days(db: AsyncSession, since: date) -> dict[str, dict[date, int]]:
    rows = await db.execute(
        select(PortWatchChokepointDaily.portid, PortWatchChokepointDaily.date, PortWatchChokepointDaily.n_tanker).where(
            PortWatchChokepointDaily.date >= since
        )
    )
    days: dict[str, dict[date, int]] = defaultdict(dict)
    for portid, day, tankers in rows:
        days[portid][day] = tankers
    return days


async def _load_last_24_hours(db: AsyncSession, now: datetime) -> dict[int, Last24Hours]:
    rows = await db.execute(
        text(f"""
            SELECT chokepoint_id,
                   COUNT(*) FILTER (WHERE inward) AS inward,
                   COUNT(*) FILTER (WHERE NOT inward) AS outward,
                   COUNT(*) FILTER (WHERE p.cargo_status = 'laden') AS loaded,
                   COUNT(*) FILTER (WHERE p.cargo_status = 'ballast') AS empty,
                   COUNT(*) FILTER (WHERE p.cargo_status NOT IN ('laden', 'ballast')) AS cargo_unknown
            FROM chokepoint_passages p JOIN vessels v USING (mmsi)
            WHERE {COMMERCIAL_TANKER_SQL_PREDICATE} AND passed_at > :since AND passed_at <= :now AND silence_hours <= :max_silence
            GROUP BY chokepoint_id
        """),
        {"since": now - timedelta(hours=24), "now": now, "max_silence": DAY_KNOWN_MAX_SILENCE_HOURS},
    )
    return {r.chokepoint_id: Last24Hours(**{k: v for k, v in r._mapping.items() if k != "chokepoint_id"}) for r in rows}


async def _load_usual_silence(db: AsyncSession, since: date) -> dict[int, float]:
    """For how many hours half of the ships are not heard around the line."""
    silence = func.percentile_cont(0.5).within_group(ChokepointPassage.silence_hours)
    rows = await db.execute(
        select(ChokepointPassage.chokepoint_id, silence)
        .where(
            ChokepointPassage.passed_at >= datetime.combine(since, datetime.min.time(), timezone.utc),
            of_shown_ship(ChokepointPassage.mmsi),
        )
        .group_by(ChokepointPassage.chokepoint_id)
    )
    return dict(rows.tuples().all())


def judge_own_count(
    ships: Mapping[date, int],
    heard: set[date],
    portwatch: Mapping[date, int],
    today: date,
    counted_from: date,
    usual_silence: float,
) -> OwnCount:
    """Whether our own count of a chokepoint can be shown, and for which days it has a number.

    ``ships``: how many passed, only days with at least one. ``heard``: days with enough ships near the line.

    So few tankers sail near Hormuz since it closed that a day there looks like one we could not hear. The ships
    that did pass were still heard, so such a chokepoint keeps its count, as a minimum. But where we count less
    than a quarter of what PortWatch sees, the count says more about our receivers than about the ships.
    """
    recent = [today - timedelta(days=age) for age in range(1, RECENT_DAYS + 1)]
    is_minimum = sum(day in heard for day in recent) < _MIN_RECENT_DAYS
    if is_minimum and (counted_from > recent[-1] or not any(day in ships for day in recent)):
        return _NO_OWN_COUNT
    counted = {day: ships.get(day, 0) for day in portwatch if counted_from <= day < today}
    share_of_all_days = share_we_hear(counted, portwatch)
    if share_of_all_days is not None and share_of_all_days < _TOO_SMALL_A_PART:
        return _NO_OWN_COUNT
    share = share_we_hear({day: ships.get(day, 0) for day in heard}, portwatch)
    misses_ships = share is not None and share < _HEARS_A_PART
    hears_a_part = is_minimum or misses_ships or usual_silence > _LONG_SILENCE_HOURS
    known = frozenset((heard | set(ships)) - {today})
    return OwnCount("part" if hears_a_part else "good", known, is_minimum)


async def _load_own_counts(
    db: AsyncSession, since: date, today: date
) -> dict[int, tuple[OwnCount, Mapping[date, Counter]]]:
    """Per chokepoint with an own count: what it is worth, and the ships per day."""
    counted_from = await counted_since(db)
    if counted_from is None:
        return {}
    since = max(counted_from, min(since, today - timedelta(days=OWN_NORMAL_DAYS + RECENT_DAYS + 1)))
    heard_days = await _load_heard_days(db, since)
    own_days = await _load_own_days(db, since)
    portwatch_days = await _load_portwatch_days(db, since)
    usual_silence = await _load_usual_silence(db, today - timedelta(days=RECENT_DAYS))
    chokepoints = await db.execute(
        select(Chokepoint.id, Chokepoint.portwatch_id).where(Chokepoint.passage_line.isnot(None))
    )
    counts = {}
    for chokepoint_id, portwatch_id in chokepoints.tuples():
        days = own_days.get(chokepoint_id, {})
        count = judge_own_count(
            {day: ships.total() for day, ships in days.items()},
            heard_days.get(chokepoint_id, set()),
            portwatch_days.get(portwatch_id, {}),
            today,
            counted_from,
            usual_silence.get(chokepoint_id, 0.0),
        )
        if count.hearing != "none":
            counts[chokepoint_id] = count, days
    return counts


async def load_counted_days(db: AsyncSession, since: date) -> dict[int, frozenset[date]]:
    """The full days that have a number, per chokepoint with an own count of its own.

    Any other day is unknown. It must never be shown, averaged or compared as 0. A chokepoint that is not
    here has no own count at all.
    """
    counts = await _load_own_counts(db, since, datetime.now(timezone.utc).date())
    return {
        chokepoint_id: frozenset(day for day in count.known_days if day >= since)
        for chokepoint_id, (count, _) in counts.items()
    }


def _own_traffic(
    count: OwnCount, days: Mapping[date, Counter], last_24_hours: Optional[Last24Hours], today: date
) -> OwnTraffic:
    yesterday = today - timedelta(days=1)
    ships = {day: days[day].total() if day in days else 0 for day in count.known_days}
    recent = [yesterday - timedelta(days=age) for age in range(RECENT_DAYS)]
    if not count.is_minimum:
        recent = [day for day in recent if day in ships]

    def per_day(direction: str) -> float:
        return round(sum(days[day][direction] for day in recent if day in days) / len(recent), 1)

    if count.is_minimum:  # All 7 days, also those without a ship: at least so many passed
        total = round(sum(ships.get(day, 0) for day in recent) / len(recent), 1)
        comparison = TrafficComparison(total, None, UNKNOWN)
    else:
        comparable = {day: number for day, number in ships.items() if day >= OWN_NORMAL_SINCE}
        comparison = compare_with_normal(comparable, yesterday, OWN_NORMAL_DAYS, _OWN_MIN_NORMAL_DAYS)
        now = compare_with_normal(ships, yesterday, OWN_NORMAL_DAYS, _OWN_MIN_NORMAL_DAYS)
        comparison = comparison._replace(per_day=now.per_day)
    return OwnTraffic(
        last_24_hours=last_24_hours or Last24Hours(),
        per_day=comparison.per_day,
        is_minimum=count.is_minimum,
        inward_per_day=per_day("in"),
        outward_per_day=per_day("out"),
        normal_per_day=comparison.normal_per_day,
        level=comparison.level,
    )


def _portwatch_traffic(days: Mapping[date, int]) -> PortWatchTraffic:
    last_day = max(days)
    comparison = compare_with_normal(days, last_day, PORTWATCH_NORMAL_DAYS, _PORTWATCH_MIN_NORMAL_DAYS)
    year_ago = _known(days, last_day - timedelta(days=364), RECENT_DAYS)
    return PortWatchTraffic(
        last_day=last_day,
        per_day=comparison.per_day,
        normal_per_day=comparison.normal_per_day,
        year_ago_per_day=round(mean(year_ago), 1) if len(year_ago) >= _MIN_RECENT_DAYS else None,
        level=comparison.level,
    )


def _verdict(hearing: str, own: Optional[OwnTraffic], portwatch: Optional[PortWatchTraffic]) -> Verdict:
    """Our own count when we hear well, else the satellite count.

    A strait that has been closed for most of a year makes that low level its "normal". So when there are far
    fewer ships than in the same week of last year, that is what counts.
    """
    if portwatch and _level(portwatch.per_day, portwatch.year_ago_per_day, RECENT_DAYS) == "far_below":
        return Verdict("far_below", "portwatch", "year_ago")
    if own and own.level != UNKNOWN and (hearing == "good" or portwatch is None):
        return Verdict(own.level, "own", "normal")
    if portwatch:
        return Verdict(portwatch.level, "portwatch", "normal")
    return Verdict(UNKNOWN, None, None)


def share_we_hear(own: DailyCounts, portwatch: Mapping[date, int]) -> Optional[float]:
    """Our count divided by the one of PortWatch, on the days that both have."""
    both = [day for day in portwatch if own.get(day) is not None]
    both = sorted(both)[-OWN_NORMAL_DAYS:]
    satellite = sum(portwatch[day] for day in both)
    if len(both) < _MIN_RECENT_DAYS or not satellite:
        return None
    return round(sum(own[day] for day in both) / satellite, 2)


async def get_chokepoint_traffic(db: AsyncSession, now: Optional[datetime] = None) -> list[ChokepointTraffic]:
    """Every chokepoint we count, with what each source says."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    own_counts = await _load_own_counts(db, today, today)
    portwatch_days = await _load_portwatch_days(db, today - timedelta(days=400))
    last_24_hours = await _load_last_24_hours(db, now)
    chokepoints = await db.execute(
        select(Chokepoint).where(Chokepoint.passage_line.isnot(None)).order_by(Chokepoint.name)
    )

    result = []
    for chokepoint in chokepoints.scalars():
        count, days = own_counts.get(chokepoint.id, (_NO_OWN_COUNT, {}))
        satellite = portwatch_days.get(chokepoint.portwatch_id, {})
        own = None
        if count.hearing != "none":
            own = _own_traffic(count, days, last_24_hours.get(chokepoint.id), today)
        portwatch = _portwatch_traffic(satellite) if satellite else None
        verdict = _verdict(count.hearing, own, portwatch)
        result.append(
            ChokepointTraffic(
                id=chokepoint.id,
                name=chokepoint.name,
                region=chokepoint.region,
                oil_reason=chokepoint.oil_reason,
                inward_label=chokepoint.inward_label,
                outward_label=chokepoint.outward_label,
                hearing=count.hearing,
                level=verdict.level,
                level_source=verdict.source,
                level_against=verdict.against,
                own=own,
                portwatch=portwatch,
            )
        )
    return result


async def get_chokepoint_statuses(db: AsyncSession, hours: int = 24) -> list[ChokepointResponse]:
    """For the map and the short lists: the line, the ships that passed in the last hours, and the verdict."""
    now = datetime.now(timezone.utc)
    passed = select(ChokepointPassage.chokepoint_id, func.count()).group_by(ChokepointPassage.chokepoint_id)
    passed = passed.where(of_shown_ship(ChokepointPassage.mmsi))
    if hours:
        passed = passed.where(
            ChokepointPassage.passed_at > now - timedelta(hours=hours),
            ChokepointPassage.silence_hours <= DAY_KNOWN_MAX_SILENCE_HOURS,
        )
    ships = dict((await db.execute(passed)).tuples().all())
    lines = dict(
        (
            await db.execute(select(Chokepoint.id, func.ST_AsGeoJSON(Chokepoint.passage_line)).where(Chokepoint.passage_line.isnot(None)))
        ).tuples().all()
    )
    flows = dict((await db.execute(select(Chokepoint.id, Chokepoint.avg_daily_oil_flow_mbd))).tuples().all())
    return [
        ChokepointResponse(
            id=traffic.id,
            name=traffic.name,
            region=traffic.region,
            avg_daily_oil_flow_mbd=flows[traffic.id],
            current_vessel_count=ships.get(traffic.id, 0) if traffic.own else None,
            congestion_status=_STATUS_BY_LEVEL[traffic.level],
            gate_line_geojson=json.loads(lines[traffic.id]),
        )
        for traffic in await get_chokepoint_traffic(db, now)
    ]


async def get_chokepoint_history(
    db: AsyncSession, chokepoint_id: int, days: int, now: Optional[datetime] = None
) -> Optional[ChokepointHistoryResponse]:
    """Both sources per day, side by side. The present day is left out: it is not over yet."""
    chokepoint = await db.get(Chokepoint, chokepoint_id)
    if chokepoint is None or chokepoint.passage_line is None:
        return None
    today = (now or datetime.now(timezone.utc)).date()
    since = today - timedelta(days=days)
    count, own = (await _load_own_counts(db, since, today)).get(chokepoint_id, (_NO_OWN_COUNT, {}))
    satellite = (await _load_portwatch_days(db, since)).get(chokepoint.portwatch_id, {})
    series = []
    for age in range(days, 0, -1):
        day = today - timedelta(days=age)
        counts = own.get(day, Counter()) if day in count.known_days else None
        series.append(
            ChokepointDay(
                day=day,
                inward=counts["in"] if counts is not None else None,
                outward=counts["out"] if counts is not None else None,
                portwatch=satellite.get(day),
            )
        )
    return ChokepointHistoryResponse(
        id=chokepoint.id,
        name=chokepoint.name,
        inward_label=chokepoint.inward_label,
        outward_label=chokepoint.outward_label,
        days=series,
    )
