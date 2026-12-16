"""Track on which UTC dates the tracker actually had data (and where it was blind).

One row per day in ``data_coverage_daily``:

* ``blind``   - no usable positions (receiver down / no ingestion) or <6 active hours.
* ``partial`` - positions exist but the day is thin: gaps in the day (<20 active hours) or
                a much smaller vessel footprint than the recent baseline (<50 %).
* ``ok``      - normal day.

Port statistics for ``blind`` days must not be trusted (and cannot be backfilled).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import DataCoverageDaily

logger = logging.getLogger(__name__)

REFRESH_INTERVAL_SECONDS = 30 * 60
REFRESH_LOOKBACK_DAYS = 3
BLIND_MAX_ACTIVE_HOURS = 5  # fewer hours with data than this => blind
PARTIAL_MAX_ACTIVE_HOURS = 19  # fewer than 20 => partial
MIN_VESSEL_RATIO = 0.5
BASELINE_DAYS = 14


def classify_coverage(
    positions: int,
    vessels: int,
    active_hours: int,
    baseline_vessels: Optional[float],
) -> tuple[str, Optional[str], Optional[float]]:
    """Return ``(status, reason, vessel_ratio)`` for one day."""
    ratio = round(vessels / baseline_vessels, 3) if baseline_vessels and baseline_vessels > 0 else None
    if positions <= 0:
        return "blind", "no_positions", ratio
    if active_hours <= BLIND_MAX_ACTIVE_HOURS:
        return "blind", "ais_outage", ratio
    if active_hours <= PARTIAL_MAX_ACTIVE_HOURS:
        return "partial", "gaps_in_day", ratio
    if ratio is not None and ratio < MIN_VESSEL_RATIO:
        return "partial", "reduced_footprint", ratio
    return "ok", None, ratio


async def _baseline_vessels(session, end: date) -> Optional[float]:
    """Median daily distinct vessels over the BASELINE_DAYS days before `end` (today excluded)."""
    row = (
        await session.execute(
            text(
                """
                SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY v) AS med FROM (
                    SELECT COUNT(DISTINCT mmsi) AS v
                    FROM vessel_positions
                    WHERE time >= :s AND time < :e
                    GROUP BY time::date
                ) t
                """
            ),
            {"s": datetime.combine(end - timedelta(days=BASELINE_DAYS), datetime.min.time(), timezone.utc),
             "e": datetime.combine(end, datetime.min.time(), timezone.utc)},
        )
    ).one_or_none()
    return float(row.med) if row and row.med is not None else None


async def refresh_coverage(
    start: date,
    end: date,
    baseline: Optional[float] = None,
) -> list[dict]:
    """(Re)compute coverage rows for ``start..end`` inclusive and upsert them."""
    if end < start:
        return []
    out: list[dict] = []
    async with async_session() as session:
        if baseline is None:
            baseline = await _baseline_vessels(session, min(end, datetime.now(timezone.utc).date()))
        rows = (
            await session.execute(
                text(
                    """
                    SELECT time::date AS d,
                           COUNT(*) AS n,
                           COUNT(DISTINCT mmsi) AS v,
                           COUNT(DISTINCT date_trunc('hour', time)) AS hrs
                    FROM vessel_positions
                    WHERE time >= :s AND time < :e
                    GROUP BY 1
                    """
                ),
                {"s": datetime.combine(start, datetime.min.time(), timezone.utc),
                 "e": datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc)},
            )
        ).all()
        by_day = {r.d: r for r in rows}

        stat_rows = (
            await session.execute(
                text(
                    """
                    SELECT stat_date AS d, COUNT(*) AS ports,
                           CASE WHEN bool_or(data_source = 'live') THEN 'live' ELSE 'backfill' END AS src
                    FROM port_daily_stats
                    WHERE stat_date BETWEEN :s AND :e
                    GROUP BY 1
                    """
                ),
                {"s": start, "e": end},
            )
        ).all()
        stats_by_day = {r.d: r for r in stat_rows}

        d = start
        while d <= end:
            r = by_day.get(d)
            n, v, hrs = (int(r.n), int(r.v), int(r.hrs)) if r else (0, 0, 0)
            status, reason, ratio = classify_coverage(n, v, hrs, baseline)
            st = stats_by_day.get(d)
            rec = {
                "stat_date": d,
                "status": status,
                "reason": reason,
                "positions_count": n,
                "distinct_vessels": v,
                "active_hours": hrs,
                "baseline_vessels": int(baseline) if baseline else None,
                "vessel_ratio": ratio,
                "port_stats_ports": int(st.ports) if st else 0,
                "port_stats_source": st.src if st else "none",
            }
            out.append(rec)
            stmt = pg_insert(DataCoverageDaily).values(**rec, updated_at=datetime.now(timezone.utc))
            stmt = stmt.on_conflict_do_update(
                index_elements=["stat_date"],
                set_={k: getattr(stmt.excluded, k) for k in (*rec.keys(), "updated_at") if k != "stat_date"},
            )
            await session.execute(stmt)
            d += timedelta(days=1)
        await session.commit()
    return out


async def ensure_history(chunk_days: int = 30) -> int:
    """Fill the ledger for every day since the first stored position (runs once at startup if sparse)."""
    async with async_session() as session:
        first = (await session.execute(text("SELECT MIN(time)::date AS d FROM vessel_positions"))).scalar()
        have = (await session.execute(text("SELECT COUNT(*) FROM data_coverage_daily"))).scalar() or 0
    if first is None:
        return 0
    today = datetime.now(timezone.utc).date()
    if have >= (today - first).days:
        return 0
    baseline = None
    async with async_session() as session:
        baseline = await _baseline_vessels(session, today)
    n, d = 0, first
    while d <= today:
        e = min(d + timedelta(days=chunk_days - 1), today)
        n += len(await refresh_coverage(d, e, baseline=baseline))
        d = e + timedelta(days=1)
    logger.info("DataCoverageTracker: backfilled coverage ledger for %d days", n)
    return n


class DataCoverageTracker:
    """Keeps the coverage ledger complete and the last few days fresh."""

    async def run_periodic(self):
        await asyncio.sleep(60)
        try:
            await ensure_history()
        except asyncio.CancelledError:
            return
        except Exception as e:  # noqa: BLE001
            logger.error(f"DataCoverageTracker history fill error: {e}")
        while True:
            try:
                today = datetime.now(timezone.utc).date()
                await refresh_coverage(today - timedelta(days=REFRESH_LOOKBACK_DAYS), today)
            except asyncio.CancelledError:
                break
            except Exception as e:  # noqa: BLE001
                logger.error(f"DataCoverageTracker error: {e}")
            await asyncio.sleep(REFRESH_INTERVAL_SECONDS)
