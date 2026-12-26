"""Current value and normal level of every metric an alert rule can watch.

A target is left out when either side is unknown: too few port calls, too short a
history, or the tracker itself was blind. An outage must not look like a quiet port.
"""

from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataCoverageDaily, OilPriceIntraday, Port, PortDailyStat, Vessel
from app.services.passage_history import counted_since
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS
from app.services.port_inbound import LIVE_RECENCY
from app.types.alert_rules import Measurement
from app.services.ship_records import is_latest_record
from app.utils.port_zones import commercial_tanker_filter

BASELINE_DAYS = 7
MIN_BASELINE_DAYS = 5
MIN_CALLS_PER_PERIOD = 5
BRENT_SYMBOL = "BZ=F"
# Until enough hours have passed, today is labelled blind however well the feeds work
TODAY_COVERAGE_RELIABLE_HOUR = 8
MAX_PRICE_AGE = timedelta(days=4)  # a long weekend

_PORT_WAIT_SQL = text("""
    SELECT p.id, p.name,
           AVG(b.wait_hours) FILTER (WHERE b.berth_start >= :current_start) AS current_wait,
           AVG(b.wait_hours) FILTER (WHERE b.berth_start < :current_start) AS previous_wait
    FROM port_berthings b
    JOIN ports p ON p.id = b.port_id
    WHERE b.arrival_known
      AND b.berth_start >= :previous_start AND b.berth_start < :now
      AND NOT (b.berth_start AT TIME ZONE 'UTC')::date = ANY(CAST(:blind_days AS date[]))
    GROUP BY p.id, p.name
    HAVING COUNT(*) FILTER (WHERE b.berth_start >= :current_start) >= :min_calls
       AND COUNT(*) FILTER (WHERE b.berth_start < :current_start) >= :min_calls
""")

# days_ago 0 is the last 24 h, 1 the 24 h before that, and so on
_CHOKEPOINT_TRANSITS_SQL = text("""
    SELECT c.id, c.name,
           FLOOR(EXTRACT(EPOCH FROM (CAST(:now AS timestamptz) - p.passed_at)) / 86400)::int AS days_ago,
           COUNT(*) AS tankers
    FROM chokepoint_passages p
    JOIN chokepoints c ON c.id = p.chokepoint_id
    WHERE p.passed_at > :since AND p.passed_at <= :now AND p.silence_hours <= :max_silence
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
    period = timedelta(days=BASELINE_DAYS)
    previous_start = now - 2 * period
    rows = await db.execute(
        _PORT_WAIT_SQL,
        {
            "now": now,
            "current_start": now - period,
            "previous_start": previous_start,
            "blind_days": sorted(await _blind_days(db, previous_start.date(), now)),
            "min_calls": MIN_CALLS_PER_PERIOD,
        },
    )
    return [Measurement(r.id, r.name, float(r.current_wait), float(r.previous_wait)) for r in rows]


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
    window = [today - timedelta(days=age) for age in range(1, BASELINE_DAYS + 1)]
    blind_days = await _blind_days(db, window[-1], now)
    if today in blind_days:
        return []

    waiting_now = await _waiting_now(db, now)
    ports = await db.execute(
        select(Port.id, Port.name, func.min(PortDailyStat.stat_date).label("tracked_since"))
        .join(PortDailyStat, PortDailyStat.port_id == Port.id)
        .group_by(Port.id, Port.name)
    )
    daily = await db.execute(
        select(PortDailyStat.port_id, PortDailyStat.stat_date, PortDailyStat.anchored_waiting_count).where(
            PortDailyStat.stat_date >= window[-1], PortDailyStat.stat_date < today
        )
    )
    counts = {(port_id, day): count for port_id, day, count in daily}

    measurements = []
    for port_id, name, tracked_since in ports:
        # A tracked day with no row means nobody was waiting
        history = [counts.get((port_id, d), 0) for d in window if d >= tracked_since and d not in blind_days]
        if len(history) >= MIN_BASELINE_DAYS:
            measurements.append(
                Measurement(port_id, name, float(waiting_now.get(port_id, 0)), float(median(history)))
            )
    return measurements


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

    names: dict[int, str] = {}
    tankers: dict[int, dict[int, int]] = {}
    for r in await db.execute(
        _CHOKEPOINT_TRANSITS_SQL, {"now": now, "since": since, "max_silence": DAY_KNOWN_MAX_SILENCE_HOURS}
    ):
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
