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
from app.types.chokepoints import TrafficComparison, Verdict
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
_LONG_SILENCE_HOURS = 3.0

UNKNOWN = "unknown"
_STATUS_BY_LEVEL = {"far_below": "low", "below": "low", "normal": "normal", "above": "congested", "unknown": "unknown"}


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


async def load_counted_days(db: AsyncSession, since: date) -> dict[int, set[date]]:
    """Per chokepoint the days that have a number: ships were heard near it, and the recount of the past got there.

    Any other day is unknown. It must never be shown, averaged or compared as 0.
    """
    counted = await counted_since(db)
    if counted is None:
        return {}
    since = max(since, counted)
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


def _own_daily(days: Mapping[date, Counter], heard: set[date]) -> dict[date, int]:
    return {day: days[day].total() if day in days else 0 for day in heard}


def _own_traffic(
    days: Mapping[date, Counter], heard: set[date], last_24_hours: Optional[Last24Hours], today: date
) -> OwnTraffic:
    yesterday = today - timedelta(days=1)
    per_day_of_ships = _own_daily(days, heard)
    comparable = {day: ships for day, ships in per_day_of_ships.items() if day >= OWN_NORMAL_SINCE}
    comparison = compare_with_normal(comparable, yesterday, OWN_NORMAL_DAYS, _OWN_MIN_NORMAL_DAYS)
    now = compare_with_normal(per_day_of_ships, yesterday, OWN_NORMAL_DAYS, _OWN_MIN_NORMAL_DAYS)
    recent = [day for age in range(RECENT_DAYS) if (day := yesterday - timedelta(days=age)) in heard]

    def per_day(direction: str) -> float:
        return round(sum(days[day][direction] for day in recent if day in days) / len(recent), 1)

    return OwnTraffic(
        last_24_hours=last_24_hours or Last24Hours(),
        per_day=now.per_day,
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


def _hearing(heard: set[date], today: date, share: Optional[float], usual_silence: float) -> str:
    recent = sum(today - timedelta(days=age) in heard for age in range(1, RECENT_DAYS + 1))
    if recent < _MIN_RECENT_DAYS:
        return "none"
    misses_ships = share is not None and share < _HEARS_A_PART
    return "part" if misses_ships or usual_silence > _LONG_SILENCE_HOURS else "good"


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
    own_since = today - timedelta(days=OWN_NORMAL_DAYS + RECENT_DAYS + 1)
    heard_days = await load_counted_days(db, own_since)
    own_days = await _load_own_days(db, own_since)
    portwatch_days = await _load_portwatch_days(db, today - timedelta(days=400))
    last_24_hours = await _load_last_24_hours(db, now)
    usual_silence = await _load_usual_silence(db, today - timedelta(days=RECENT_DAYS))
    chokepoints = await db.execute(
        select(Chokepoint).where(Chokepoint.passage_line.isnot(None)).order_by(Chokepoint.name)
    )

    result = []
    for chokepoint in chokepoints.scalars():
        heard = heard_days.get(chokepoint.id, set()) - {today}
        days = own_days.get(chokepoint.id, {})
        satellite = portwatch_days.get(chokepoint.portwatch_id, {})
        share = share_we_hear(_own_daily(days, heard), satellite)
        hearing = _hearing(heard, today, share, usual_silence.get(chokepoint.id, 0.0))
        own = None if hearing == "none" else _own_traffic(days, heard, last_24_hours.get(chokepoint.id), today)
        portwatch = _portwatch_traffic(satellite) if satellite else None
        verdict = _verdict(hearing, own, portwatch)
        result.append(
            ChokepointTraffic(
                id=chokepoint.id,
                name=chokepoint.name,
                region=chokepoint.region,
                oil_reason=chokepoint.oil_reason,
                inward_label=chokepoint.inward_label,
                outward_label=chokepoint.outward_label,
                hearing=hearing,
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
    heard = (await load_counted_days(db, since)).get(chokepoint_id, set())
    own = (await _load_own_days(db, since)).get(chokepoint_id, {})
    satellite = (await _load_portwatch_days(db, since)).get(chokepoint.portwatch_id, {})
    series = []
    for age in range(days, 0, -1):
        day = today - timedelta(days=age)
        counts = own.get(day, Counter()) if day in heard else None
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
