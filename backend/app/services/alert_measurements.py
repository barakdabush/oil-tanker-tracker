"""Current value and normal level of every metric an alert rule can watch.

A target is left out when either side is unknown: too few port calls, too short a
history, or the tracker itself was blind. An outage must not look like a quiet port.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataCoverageDaily, OilPriceIntraday, Port, Vessel
from app.services.chokepoint_traffic import load_counted_days
from app.services.passage_history import counted_since
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS
from app.services.port_days import typical_wait
from app.services.port_reception import LIVE_RECENCY, silent_ports_now
from app.services.port_usual import load_usual_ships
from app.types.alert_rules import Measurement
from app.services.ship_records import is_latest_record
from app.utils.port_zones import COMMERCIAL_TANKER_SQL_PREDICATE, commercial_tanker_filter

BASELINE_DAYS = 7
MIN_BASELINE_DAYS = 5
MIN_CALLS_PER_PERIOD = 5
USUAL_WAIT_DAYS = 30
BRENT_SYMBOL = "BZ=F"
# Until enough hours have passed, today is labelled blind however well the feeds work
TODAY_COVERAGE_RELIABLE_HOUR = 8
MAX_PRICE_AGE = timedelta(days=4)  # a long weekend

_PORT_WAIT_SQL = text(f"""
    SELECT p.id, p.name, b.wait_hours, b.berth_start >= :current_start AS is_recent
    FROM port_berthings b
    JOIN ports p ON p.id = b.port_id
    JOIN vessels v ON v.mmsi = b.mmsi AND {COMMERCIAL_TANKER_SQL_PREDICATE}
    WHERE b.arrival_known
      AND b.berth_start >= :usual_start AND b.berth_start < :now
      AND NOT (b.berth_start AT TIME ZONE 'UTC')::date = ANY(CAST(:blind_days AS date[]))
""")

# days_ago 0 is the last 24 h, 1 the 24 h before that, and so on
_CHOKEPOINT_TRANSITS_SQL = text(f"""
    SELECT c.id, c.name,
           FLOOR(EXTRACT(EPOCH FROM (CAST(:now AS timestamptz) - p.passed_at)) / 86400)::int AS days_ago,
           COUNT(*) AS tankers
    FROM chokepoint_passages p
    JOIN chokepoints c ON c.id = p.chokepoint_id
    JOIN vessels v ON v.mmsi = p.mmsi
    WHERE {COMMERCIAL_TANKER_SQL_PREDICATE} AND p.passed_at > :since AND p.passed_at <= :now AND p.silence_hours <= :max_silence
    GROUP BY c.id, c.name, days_ago
""")


async def _blind_days(db: AsyncSession, since: date, now: datetime) -> set[date]:
    rows = await db.execute(
        select(DataCoverageDaily.stat_date).where(
            DataCoverageDaily.stat_date >= since, DataCoverageDaily.status == "blind"
        )
    )
    blind_days = set(rows.scalars().all())
    if now.hour < TODAY_COVERAGE_RELIABLE_HOUR:
        blind_days.discard(now.date())
    return blind_days


async def measure_port_waits(db: AsyncSession, now: datetime) -> list[Measurement]:
    """The typical wait of the last 7 days against the typical wait of the 30 days before them."""
    current_start = now - timedelta(days=BASELINE_DAYS)
    usual_start = current_start - timedelta(days=USUAL_WAIT_DAYS)
    rows = await db.execute(
        _PORT_WAIT_SQL,
        {
            "now": now,
            "current_start": current_start,
            "usual_start": usual_start,
            "blind_days": sorted(await _blind_days(db, usual_start.date(), now)),
        },
    )
    names: dict[int, str] = {}
    recent: dict[int, list[float]] = defaultdict(list)
    usual: dict[int, list[float]] = defaultdict(list)
    for r in rows:
        names[r.id] = r.name
        (recent if r.is_recent else usual)[r.id].append(float(r.wait_hours))
    return [
        Measurement(port_id, name, typical_wait(recent[port_id]), typical_wait(usual[port_id]))
        for port_id, name in names.items()
        if min(len(recent[port_id]), len(usual[port_id])) >= MIN_CALLS_PER_PERIOD
    ]


async def _waiting_now(db: AsyncSession, now: datetime) -> dict[int, int]:
    rows = await db.execute(
        select(Vessel.current_port_id, func.count())
        .where(
            Vessel.current_port_id.isnot(None),
            Vessel.operational_state == "anchored_waiting",
            Vessel.last_seen >= now - LIVE_RECENCY,
            commercial_tanker_filter(Vessel),
            is_latest_record(Vessel),
        )
        .group_by(Vessel.current_port_id)
    )
    return {port_id: count for port_id, count in rows}


async def measure_port_queues(db: AsyncSession, now: datetime) -> list[Measurement]:
    today = now.date()
    if today in await _blind_days(db, today, now):
        return []

    waiting_now = await _waiting_now(db, now)
    usual = await load_usual_ships(db, today)
    silent = await silent_ports_now(db, usual.keys() - waiting_now.keys(), now)
    ports = await db.execute(select(Port.id, Port.name).where(Port.id.in_(usual.keys() - silent)))
    return [
        Measurement(port_id, name, float(waiting_now.get(port_id, 0)), float(usual[port_id].recent_waiting))
        for port_id, name in ports
        if usual[port_id].recent_days >= MIN_BASELINE_DAYS
    ]


async def measure_chokepoint_transits(db: AsyncSession, now: datetime) -> list[Measurement]:
    since = now - timedelta(days=BASELINE_DAYS + 1)
    counted = await counted_since(db)
    if counted is None or counted > since.date():  # The recount of the past has not reached these days
        return []
    blind_days = await _blind_days(db, since.date(), now)

    def was_blind(days_ago: int) -> bool:
        end = now - timedelta(days=days_ago)
        return end.date() in blind_days or (end - timedelta(days=1)).date() in blind_days

    if was_blind(0):
        return []

    has_own_count = await load_counted_days(db, since.date())
    names: dict[int, str] = {}
    tankers: dict[int, dict[int, int]] = {}
    for r in await db.execute(
        _CHOKEPOINT_TRANSITS_SQL, {"now": now, "since": since, "max_silence": DAY_KNOWN_MAX_SILENCE_HOURS}
    ):
        if r.id not in has_own_count:
            continue
        names[r.id] = r.name
        tankers.setdefault(r.id, {})[r.days_ago] = r.tankers

    measurements = []
    for chokepoint_id, by_day in tankers.items():
        # A day with no tanker at all in a strait is a coverage gap, not a quiet day
        history = [by_day[d] for d in range(1, BASELINE_DAYS + 1) if d in by_day and not was_blind(d)]
        if len(history) >= MIN_BASELINE_DAYS:
            measurements.append(
                Measurement(
                    chokepoint_id, names[chokepoint_id], float(by_day.get(0, 0)), sum(history) / len(history)
                )
            )
    return measurements


async def _brent_bar(db: AsyncSession, at: datetime) -> Optional[OilPriceIntraday]:
    """The last Brent bar at or before `at`."""
    return (
        await db.execute(
            select(OilPriceIntraday)
            .where(OilPriceIntraday.symbol == BRENT_SYMBOL, OilPriceIntraday.bar_time <= at)
            .order_by(OilPriceIntraday.bar_time.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def measure_brent_price(db: AsyncSession, now: datetime) -> list[Measurement]:
    latest = await _brent_bar(db, now)
    if latest is None or now - latest.bar_time > MAX_PRICE_AGE:
        return []
    earlier = await _brent_bar(db, latest.bar_time - timedelta(hours=24))
    if earlier is None or latest.bar_time - earlier.bar_time > MAX_PRICE_AGE:
        return []
    return [Measurement(0, "Brent", float(latest.close), float(earlier.close))]


_MEASURE_BY_METRIC = {
    "port_wait_hours": measure_port_waits,
    "port_waiting_ships": measure_port_queues,
    "chokepoint_transits": measure_chokepoint_transits,
    "brent_price": measure_brent_price,
}


async def measure_metric(db: AsyncSession, metric: str, now: Optional[datetime] = None) -> list[Measurement]:
    return await _MEASURE_BY_METRIC[metric](db, now or datetime.now(timezone.utc))
