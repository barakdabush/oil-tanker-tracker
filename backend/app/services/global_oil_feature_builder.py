"""Daily feature aggregation service.

Collects 15 oil market features from existing vessel tracking data
and upserts them into the oil_market_snapshots table.
Runs daily at ~00:15 UTC via the worker.
"""

import asyncio
import logging
import math
import time
from datetime import datetime, timezone, timedelta, date

from sqlalchemy import select, func, and_, exists, or_, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.services.daily_ship_counts import count_floating_storage, count_possibly_dark
from app.services.port_wait_tracker import port_wait_index_hours
from app.models import Vessel, AISGap, ChokepointTransit, CargoEvent, DataRepairUndo, FleetMovementDaily, VesselPosition
from app.models.global_oil_features import OilMarketSnapshot
from app.models.news import NewsEvent, NewsImpactPrior
from app.services.news_clusterer import EVENT_CATEGORIES
from app.services.portwatch_fetcher import SUMMED_PORTIDS
from app.services.ship_records import is_latest_record, of_shown_ship
from app.services.sts_event_filter import (
    PortContext,
    count_sts_by_day,
    load_port_context,
    load_valid_sts_events,
)
from app.utils.geo import KNOWN_SPEED_SQL

logger = logging.getLogger(__name__)

# 1 hour between runs (keeps today's intraday vessel features up to date)
RUN_INTERVAL_SECONDS = 60 * 60
# Initial delay: ~15 minutes after midnight UTC
INITIAL_DELAY_SECONDS = 15 * 60


# STS counts read a window padded on both sides so the 24h pair dedup and the spoofing-burst
# check see neighbouring events across midnight, exactly as the Alerts API does.
STS_COUNT_PAD = timedelta(hours=24)


async def count_valid_sts_for_day(
    session, target_date: date, port_context: PortContext | None = None
) -> tuple[int, int]:
    """``(events, confirmed)`` STS transfers that started on ``target_date`` (UTC).

    Uses :func:`load_valid_sts_events`, so stored encounters the detector no longer accepts
    (in port, self-pairs, spoofing bursts, repeats of one pair) are not counted. Only the
    original contact rule is counted, so the daily series keeps one meaning.
    """
    day_start = datetime(target_date.year, target_date.month, target_date.day, tzinfo=timezone.utc)
    events = await load_valid_sts_events(
        session,
        start=day_start - STS_COUNT_PAD,
        end=day_start + timedelta(days=1) + STS_COUNT_PAD,
        port_context=port_context,
        comparable_only=True,
    )
    return count_sts_by_day(events, target_date, target_date)[target_date]


async def load_cargo_by_day(session, start: datetime, end: datetime) -> dict[date, tuple[int, float]]:
    """``{UTC day: (port calls with cargo, barrels)}`` of the ships that are shown. A day without any is missing."""
    day = func.date(func.timezone("UTC", CargoEvent.created_at)).label("day")
    query = (
        select(day, func.count(), func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0))
        .where(CargoEvent.created_at >= start, CargoEvent.created_at < end, of_shown_ship(CargoEvent.mmsi))
        .group_by("day")
    )
    return {day: (events, float(barrels)) for day, events, barrels in (await session.execute(query)).all()}


class GlobalOilFeatureBuilder:
    """Aggregates daily market features from existing vessel tracking data."""

    async def run_periodic(self):
        """Run feature aggregation hourly (backfilling recent missing days + today)."""
        # Small initial delay to let the system stabilise
        await asyncio.sleep(10)
        for recompute in (self.recompute_sts_history, self.recompute_cargo_history, self.recompute_ship_history):
            try:
                await recompute()
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.error(f"{recompute.__name__} failed: {e}")
        while True:
            try:
                await self.backfill_missing_days(days=7)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Feature aggregation error: {e}")
                await asyncio.sleep(5 * 60)
                continue
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def backfill_missing_days(self, days: int = 7, include_today: bool = True):
        """Aggregate any missing dates in the last `days` days plus yesterday and today UTC."""
        today = datetime.now(timezone.utc).date()
        yesterday = today - timedelta(days=1)
        start_date = yesterday - timedelta(days=days - 1)
        async with async_session() as session:
            existing_rows = (
                await session.execute(
                    select(OilMarketSnapshot.snapshot_date).where(
                        OilMarketSnapshot.snapshot_date >= start_date
                    )
                )
            ).scalars().all()
        existing = set(existing_rows)

        for offset in range(days - 1, -1, -1):
            d = yesterday - timedelta(days=offset)
            if d not in existing or d == yesterday:
                await self.aggregate(target_date=d)
        if include_today:
            await self.aggregate(target_date=today)

    async def recompute_sts_history(self) -> int:
        """Rewrite ``sts_events_24h`` / ``sts_confirmed_24h`` on every stored snapshot.

        Snapshots before Dec 4 2026 counted every stored encounter, including the in-port
        false positives the detector stopped creating that day (~220/day against ~5 real
        ones), which put a false cliff into the series. This recounts each day with the
        current read-time filters and touches only those two columns: other features may
        depend on data that has since been pruned, so they are left as they were.

        Idempotent; runs once per worker start. Returns the number of rows changed.
        """
        started = time.time()
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(
                        OilMarketSnapshot.snapshot_date,
                        OilMarketSnapshot.sts_events_24h,
                        OilMarketSnapshot.sts_confirmed_24h,
                    ).order_by(OilMarketSnapshot.snapshot_date.asc())
                )
            ).all()
            if not rows:
                return 0
            port_context = await load_port_context(session)
            changed = 0
            for row in rows:
                total, confirmed = await count_valid_sts_for_day(
                    session, row.snapshot_date, port_context=port_context
                )
                if (row.sts_events_24h, row.sts_confirmed_24h) == (total, confirmed):
                    continue
                await session.execute(
                    update(OilMarketSnapshot)
                    .where(OilMarketSnapshot.snapshot_date == row.snapshot_date)
                    .values(sts_events_24h=total, sts_confirmed_24h=confirmed)
                )
                changed += 1
            await session.commit()
        logger.info(
            f"STS snapshot history recomputed: {changed} of {len(rows)} days changed "
            f"in {time.time() - started:.1f}s"
        )
        return changed

    async def recompute_cargo_history(self) -> int:
        """Rewrite the cargo columns of every stored snapshot, so that a changed rule for the ships shown, or a repaired
        event, reaches the past days too.

        Days before the first stored event are left as they are. Returns the number of days changed.
        """
        async with async_session() as session:
            first = (await session.execute(select(func.min(CargoEvent.created_at)))).scalar()
            if first is None:
                return 0
            cargo = await load_cargo_by_day(session, first, datetime.now(timezone.utc))
            snapshots = (
                await session.execute(
                    select(OilMarketSnapshot).where(OilMarketSnapshot.snapshot_date > first.astimezone(timezone.utc).date())
                )
            ).scalars().all()
            changed = 0
            for snapshot in snapshots:
                events, barrels = cargo.get(snapshot.snapshot_date, (0, 0.0))
                if (snapshot.cargo_events_24h, round(snapshot.estimated_volume_barrels_24h or 0)) != (events, round(barrels)):
                    snapshot.cargo_events_24h, snapshot.estimated_volume_barrels_24h = events, barrels
                    changed += 1
            await session.commit()
        logger.info(f"Cargo of past days recomputed: {changed} of {len(snapshots)} snapshots changed")
        return changed

    async def recompute_ship_history(self) -> int:
        """Count the possibly dark and the floating storage ships of every stored day again, with the rules of today.

        A day on which they could not be known loses its number. The first old values are kept in `data_repair_undo`.
        Returns the number of days changed.
        """
        async with async_session() as session:
            snapshots = (await session.execute(select(OilMarketSnapshot))).scalars().all()
            if not snapshots:
                return 0
            days = [snapshot.snapshot_date for snapshot in snapshots]
            dark = await count_possibly_dark(session, min(days), max(days), datetime.now(timezone.utc))
            storage = await count_floating_storage(session, min(days), max(days))
            changed = 0
            for snapshot in snapshots:
                day = snapshot.snapshot_date
                old = {"dark_vessels_count": snapshot.dark_vessels_count, "floating_storage_count": snapshot.floating_storage_count}
                new = {"dark_vessels_count": dark.get(day), "floating_storage_count": storage.get(day)}
                if old == new:
                    continue
                undo = pg_insert(DataRepairUndo).values(table_name="oil_market_snapshots", row_key=str(day), old_values=old)
                # Another repair may have kept other columns of this day. What was kept first stays
                kept = undo.excluded.old_values.op("||")(DataRepairUndo.old_values)
                await session.execute(
                    undo.on_conflict_do_update(index_elements=["table_name", "row_key"], set_={"old_values": kept})
                )
                for column, count in new.items():
                    setattr(snapshot, column, count)
                changed += 1
            stored_days = select(FleetMovementDaily).where(FleetMovementDaily.floating_storage_ships.isnot(None))
            for movement in (await session.execute(stored_days)).scalars():
                movement.floating_storage_ships = storage.get(movement.day)
            await session.commit()
        logger.info(f"Possibly dark and floating storage ships recounted: {changed} of {len(snapshots)} days changed")
        return changed

    async def aggregate(self, target_date: date | None = None):
        """Aggregate all 15 features for the given date (defaults to yesterday UTC).

        Uses ON CONFLICT DO UPDATE so it is safe to re-run (idempotent).
        """
        start_time = time.time()

        if target_date is None:
            target_date = (datetime.now(timezone.utc) - timedelta(days=1)).date()

        # Define the 24h window for the target date
        day_start = datetime(target_date.year, target_date.month, target_date.day, tzinfo=timezone.utc)
        day_end = day_start + timedelta(days=1)
        idle_cutoff = day_end - timedelta(hours=48)

        async with async_session() as session:
            # --- Fleet Activity (point-in-time from vessel_positions for [day_start, day_end)) ---
            fleet_row = (await session.execute(
                text(f"""
                    WITH daily_vessels AS (
                        SELECT DISTINCT ON (COALESCE(v.superseded_by_mmsi, p.mmsi)) {KNOWN_SPEED_SQL} AS speed
                        FROM vessel_positions p
                        LEFT JOIN vessels v ON v.mmsi = p.mmsi
                        WHERE p.time >= :day_start AND p.time < :day_end
                        ORDER BY COALESCE(v.superseded_by_mmsi, p.mmsi), p.time DESC
                    )
                    SELECT
                        COUNT(*) AS total_active,
                        COUNT(*) FILTER (WHERE speed > 3) AS in_transit,
                        COUNT(*) FILTER (WHERE speed <= 1) AS at_port
                    FROM daily_vessels
                """),
                {"day_start": day_start, "day_end": day_end},
            )).one()

            total_active = int(fleet_row.total_active or 0)
            vessels_in_transit = int(fleet_row.in_transit or 0)
            vessels_at_port = int(fleet_row.at_port or 0)

            from app.utils.port_zones import commercial_tanker_filter

            # On a past day the old record still stood for its ship until the new MMSI was heard
            not_heard_since = ~exists().where(
                VesselPosition.mmsi == Vessel.superseded_by_mmsi,
                VesselPosition.time > Vessel.last_seen,
                VesselPosition.time < day_end,
            )
            vessels_idle = (await session.execute(
                select(func.count()).select_from(Vessel).where(
                    and_(
                        Vessel.last_seen < idle_cutoff,
                        Vessel.last_seen >= day_end - timedelta(days=30),
                        Vessel.last_speed <= 1,
                        commercial_tanker_filter(Vessel),
                        or_(is_latest_record(Vessel), not_heard_since),
                    )
                )
            )).scalar() or 0

            # --- Dark Fleet / Sanctions Evasion ---
            # The same rule as the live count. None on a day on which it cannot be known
            now = datetime.now(timezone.utc)
            dark_count = (await count_possibly_dark(session, target_date, target_date, now)).get(target_date)

            new_gaps = (await session.execute(
                select(func.count()).select_from(AISGap).where(
                    and_(AISGap.gap_start >= day_start, AISGap.gap_start < day_end)
                )
            )).scalar() or 0

            resolved_gaps = (await session.execute(
                select(func.count()).select_from(AISGap).where(
                    and_(
                        AISGap.gap_end >= day_start,
                        AISGap.gap_end < day_end,
                        AISGap.status == "resolved",
                    )
                )
            )).scalar() or 0

            avg_gap_hours_result = (await session.execute(
                select(
                    func.avg(
                        func.extract("epoch", AISGap.gap_end - AISGap.gap_start) / 3600
                    )
                ).where(
                    and_(
                        AISGap.gap_end >= day_start,
                        AISGap.gap_end < day_end,
                        AISGap.status == "resolved",
                    )
                )
            )).scalar()
            avg_gap_duration = round(float(avg_gap_hours_result), 2) if avg_gap_hours_result is not None else None

            # --- STS Transfers (same read-time filters as the Alerts API; by event start time) ---
            sts_count, sts_confirmed = await count_valid_sts_for_day(session, target_date)

            # --- Chokepoint Traffic & Delays ---
            cp_row = (await session.execute(
                text("""
                    SELECT
                        COUNT(*) AS total_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Strait of Hormuz') AS hormuz_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Cape of Good Hope') AS cape_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Bab el-Mandeb') AS bab_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Suez Canal') AS suez_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Strait of Malacca') AS malacca_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Panama Canal') AS panama_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Turkish Straits (Bosporus)') AS turkish_transits,
                        COUNT(*) FILTER (WHERE c.name = 'Danish Straits') AS danish_transits,
                        COUNT(*) FILTER (
                            WHERE c.name NOT IN ('Strait of Hormuz', 'Bab el-Mandeb')
                        ) AS other_transits,
                        AVG(ct.transit_duration_min) FILTER (
                            WHERE ct.transit_duration_min > 0
                              AND ct.transit_duration_min <= 4320
                        ) AS avg_transit_min,
                        AVG(ct.transit_duration_min) FILTER (
                            WHERE c.name = 'Cape of Good Hope'
                              AND ct.transit_duration_min > 0
                              AND ct.transit_duration_min <= 4320
                        ) AS cape_avg_transit_min,
                        AVG(ct.transit_duration_min) FILTER (
                            WHERE c.name NOT IN ('Strait of Hormuz', 'Bab el-Mandeb')
                              AND ct.transit_duration_min > 0
                              AND ct.transit_duration_min <= 4320
                        ) AS other_avg_transit_min,
                        AVG(ct.transit_duration_min) FILTER (
                            WHERE c.name IN ('Strait of Hormuz', 'Bab el-Mandeb')
                              AND ct.transit_duration_min > 0
                              AND ct.transit_duration_min <= 4320
                        ) AS hormuz_bab_avg_transit_min
                    FROM chokepoint_transits ct
                    JOIN chokepoints c ON ct.chokepoint_id = c.id
                    WHERE ct.time >= :day_start AND ct.time < :day_end
                """),
                {"day_start": day_start, "day_end": day_end},
            )).one()

            chokepoint_total = int(getattr(cp_row, "total_transits", 0) or 0)
            hormuz_count = int(getattr(cp_row, "hormuz_transits", 0) or 0)
            cape_count = int(getattr(cp_row, "cape_transits", 0) or 0)
            bab_count = int(getattr(cp_row, "bab_transits", 0) or 0)
            suez_count = int(getattr(cp_row, "suez_transits", 0) or 0)
            malacca_count = int(getattr(cp_row, "malacca_transits", 0) or 0)
            panama_count = int(getattr(cp_row, "panama_transits", 0) or 0)
            turkish_count = int(getattr(cp_row, "turkish_transits", 0) or 0)
            danish_count = int(getattr(cp_row, "danish_transits", 0) or 0)
            other_straits_count = int(getattr(cp_row, "other_transits", 0) or 0)
            other_straits_share = (
                round((other_straits_count / chokepoint_total) * 100.0, 2)
                if chokepoint_total > 0
                else None
            )

            def _round_opt(val) -> float | None:
                return round(float(val), 2) if val is not None else None

            avg_chokepoint_transit_min = _round_opt(getattr(cp_row, "avg_transit_min", None))
            cape_avg_transit_min = _round_opt(getattr(cp_row, "cape_avg_transit_min", None))
            other_avg_transit_min = _round_opt(getattr(cp_row, "other_avg_transit_min", None))
            hormuz_bab_avg_transit_min = _round_opt(getattr(cp_row, "hormuz_bab_avg_transit_min", None))

            # --- IMF PortWatch Satellite-AIS Tanker Counts (nullable when lagged) ---
            pw_row = (await session.execute(
                text("""
                    SELECT
                        SUM(n_tanker) FILTER (WHERE portname ILIKE '%Cape of Good Hope%') AS pw_cape_tankers,
                        SUM(n_tanker) FILTER (
                            WHERE portname NOT ILIKE '%Hormuz%'
                              AND portname NOT ILIKE '%Mandeb%'
                        ) AS pw_other_tankers
                    FROM portwatch_chokepoint_daily
                    WHERE date = :target_date AND portid = ANY(:portids)
                """),
                {"target_date": target_date, "portids": list(SUMMED_PORTIDS)},
            )).one()
            pw_cape_raw = getattr(pw_row, "pw_cape_tankers", None)
            pw_other_raw = getattr(pw_row, "pw_other_tankers", None)
            portwatch_cape_tankers = int(pw_cape_raw) if pw_cape_raw is not None else None
            portwatch_other_straits_tankers = int(pw_other_raw) if pw_other_raw is not None else None

            # --- Cargo & Volume ---
            cargo_count, volume_barrels = (await load_cargo_by_day(session, day_start, day_end)).get(target_date, (0, 0.0))

            # --- Operational States & Port Congestion ---
            state_row = (await session.execute(
                text("""
                    SELECT
                        COUNT(DISTINCT mmsi) FILTER (WHERE state = 'anchored_waiting') AS anchored_waiting,
                        COUNT(DISTINCT mmsi) FILTER (WHERE state = 'in_transit_laden') AS in_transit_laden,
                        COUNT(DISTINCT mmsi) FILTER (WHERE state = 'in_transit_ballast') AS in_transit_ballast
                    FROM vessel_state_history
                    WHERE started_at < :day_end
                      AND (ended_at IS NULL OR ended_at >= :day_start)
                """),
                {"day_start": day_start, "day_end": day_end},
            )).one()

            anchored_waiting_count = int(getattr(state_row, "anchored_waiting", 0) or 0)
            floating_storage_count = (await count_floating_storage(session, target_date, target_date)).get(target_date)
            in_transit_laden_count = int(getattr(state_row, "in_transit_laden", 0) or 0)
            in_transit_ballast_count = int(getattr(state_row, "in_transit_ballast", 0) or 0)

            port_row = (await session.execute(
                text("""
                    SELECT AVG(utilization_pct) AS avg_util
                    FROM port_daily_stats
                    WHERE stat_date = :target_date
                """),
                {"target_date": target_date},
            )).one()
            # Port wait index: median across ports of each port's 7-day mean finished wait
            avg_port_wait_hours = await port_wait_index_hours(session, day_end)
            port_congestion_pct = (
                round(float(port_row.avg_util), 1)
                if getattr(port_row, "avg_util", None) is not None
                else None
            )

            # --- News & Event Intelligence + AIS x News Interactions (strictly <= day_end) ---
            news_feats = await self._compute_news_features(
                session=session,
                target_date=target_date,
                day_start=day_start,
                day_end=day_end,
                hormuz_transits=hormuz_count,
                new_ais_gaps=new_gaps,
            )

            # --- Upsert snapshot ---
            values = {
                "snapshot_date": target_date,
                "total_active_vessels": total_active,
                "vessels_in_transit": vessels_in_transit,
                "vessels_at_port": vessels_at_port,
                "vessels_idle_gt_48h": vessels_idle,
                "dark_vessels_count": dark_count,
                "new_ais_gaps_24h": new_gaps,
                "resolved_gaps_24h": resolved_gaps,
                "avg_gap_duration_hours": avg_gap_duration,
                "sts_events_24h": sts_count,
                "sts_confirmed_24h": sts_confirmed,
                "chokepoint_transits_24h": chokepoint_total,
                "strait_of_hormuz_transits": hormuz_count,
                "cape_of_good_hope_transits": cape_count,
                "bab_el_mandeb_transits": bab_count,
                "suez_canal_transits": suez_count,
                "strait_of_malacca_transits": malacca_count,
                "panama_canal_transits": panama_count,
                "turkish_straits_transits": turkish_count,
                "danish_straits_transits": danish_count,
                "other_straits_transits": other_straits_count,
                "other_straits_traffic_share_pct": other_straits_share,
                "avg_chokepoint_transit_min": avg_chokepoint_transit_min,
                "cape_of_good_hope_avg_transit_min": cape_avg_transit_min,
                "other_straits_avg_transit_min": other_avg_transit_min,
                "hormuz_bab_avg_transit_min": hormuz_bab_avg_transit_min,
                "portwatch_cape_tankers": portwatch_cape_tankers,
                "portwatch_other_straits_tankers": portwatch_other_straits_tankers,
                "cargo_events_24h": cargo_count,
                "estimated_volume_barrels_24h": volume_barrels,
                "anchored_waiting_count": anchored_waiting_count,
                "avg_port_wait_hours": avg_port_wait_hours,
                "port_congestion_pct": port_congestion_pct,
                "floating_storage_count": floating_storage_count,
                "in_transit_laden_count": in_transit_laden_count,
                "in_transit_ballast_count": in_transit_ballast_count,
                **news_feats,
            }

            stmt = pg_insert(OilMarketSnapshot).values(**values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["snapshot_date"],
                set_={k: v for k, v in values.items() if k != "snapshot_date"},
            )
            await session.execute(stmt)
            await session.commit()

        duration = time.time() - start_time
        logger.info(
            f"Feature aggregation complete for {target_date} in {duration:.1f}s — "
            f"active={total_active}, transit={vessels_in_transit}, dark={dark_count}, "
            f"STS={sts_count}, chokepoints={chokepoint_total}, cargo={cargo_count}"
        )

    async def _compute_news_features(
        self,
        session,
        target_date: date,
        day_start: datetime,
        day_end: datetime,
        hormuz_transits: int,
        new_ais_gaps: int,
    ) -> dict:
        """Compute daily decayed news pressure and AIS x News interaction features (zero look-ahead)."""
        empty = {
            "news_event_count_24h": None,
            "news_max_rank_24h": None,
            "news_net_impact_1d": None,
            "news_net_impact_7d": None,
            "news_supply_risk_score": None,
            "news_sanctions_pressure_7d": None,
            "news_opec_signal_7d": None,
            "news_hormuz_x_transit_drop": None,
            "news_sanctions_x_dark_fleet": None,
        }
        try:
            lookback_start = day_end - timedelta(days=14)
            res = await session.execute(
                select(NewsEvent).where(
                    and_(
                        NewsEvent.first_seen_at >= lookback_start,
                        NewsEvent.first_seen_at < day_end,
                    )
                )
            )
            events = [
                e for e in (res.scalars().all() or [])
                if hasattr(e, "first_seen_at") and isinstance(e.first_seen_at, datetime)
            ]
        except Exception:
            return empty

        if not events:
            return empty

        # Walk-forward priors strictly on or before target_date (anti-leakage)
        priors_1d: dict[str, float] = {}
        priors_7d: dict[str, float] = {}
        half_lives: dict[str, float] = {}
        try:
            latest_prior_date = (
                await session.execute(
                    select(func.max(NewsImpactPrior.as_of_date)).where(
                        and_(
                            NewsImpactPrior.as_of_date <= target_date,
                            NewsImpactPrior.symbol == "BZ=F",
                        )
                    )
                )
            ).scalar()
            if isinstance(latest_prior_date, date):
                p_rows = (
                    await session.execute(
                        select(NewsImpactPrior).where(
                            and_(
                                NewsImpactPrior.as_of_date == latest_prior_date,
                                NewsImpactPrior.symbol == "BZ=F",
                                NewsImpactPrior.region_scope == "global",
                            )
                        )
                    )
                ).scalars().all()
                for pr in p_rows or []:
                    if pr.horizon == "24h" and pr.shrunk_weight is not None:
                        priors_1d[pr.event_type] = float(pr.shrunk_weight)
                    elif pr.horizon == "7d" and pr.shrunk_weight is not None:
                        priors_7d[pr.event_type] = float(pr.shrunk_weight)
                    if pr.half_life_hours:
                        half_lives[pr.event_type] = float(pr.half_life_hours)
        except Exception:
            pass

        events_24h = [e for e in events if e.first_seen_at >= day_start]
        count_24h = len(events_24h)
        max_rank_24h = round(max((float(e.prior_rank_score or 0.0) for e in events_24h), default=0.0), 2)

        net_1d = 0.0
        net_7d = 0.0
        supply_risk = 0.0
        sanctions_7d = 0.0
        opec_7d = 0.0
        hormuz_news = 0.0

        supply_cats = {"chokepoint_attack_blockade", "refinery_pipeline_outage", "geopolitical_escalation"}

        for ev in events:
            age_h = max(0.0, (day_end - ev.first_seen_at).total_seconds() / 3600.0)
            cat = ev.event_type
            default_hl = EVENT_CATEGORIES.get(cat, EVENT_CATEGORIES["geopolitical_escalation"]).default_half_life_hours
            hl = max(6.0, half_lives.get(cat, default_hl))
            decay = math.exp(-math.log(2.0) * age_h / hl)

            rank_w = float(ev.prior_rank_score or 0.0) / 100.0
            direction = float(ev.effective_direction or 0.0)

            # Weight by learned shrunk_weight magnitude if available, else 1.0 prior
            w1 = max(0.25, abs(priors_1d.get(cat, 0.0))) if cat in priors_1d else 1.0
            w7 = max(0.25, abs(priors_7d.get(cat, 0.0))) if cat in priors_7d else 1.0

            net_1d += direction * rank_w * w1 * decay
            net_7d += direction * rank_w * w7 * math.exp(-math.log(2.0) * age_h / max(hl, 120.0))

            if cat in supply_cats and age_h <= 72.0:
                supply_risk += max(0.0, direction) * rank_w * decay
            if cat == "sanctions_enforcement" and age_h <= 168.0:
                sanctions_7d += rank_w * decay
            if cat == "opec_production_decision" and age_h <= 168.0:
                opec_7d += direction * rank_w * decay
            if "Strait of Hormuz" in (ev.chokepoints or []) and age_h <= 72.0:
                hormuz_news += max(0.0, direction) * rank_w * decay

        # AIS x News confirmation interactions
        # Compare today's Hormuz transits against trailing 14d baseline if available
        hormuz_baseline = None
        try:
            hb = (
                await session.execute(
                    select(func.avg(OilMarketSnapshot.strait_of_hormuz_transits)).where(
                        and_(
                            OilMarketSnapshot.snapshot_date >= target_date - timedelta(days=14),
                            OilMarketSnapshot.snapshot_date < target_date,
                        )
                    )
                )
            ).scalar()
            if hb is not None:
                hb_float = float(hb)
                if math.isfinite(hb_float) and hb_float > 0:
                    hormuz_baseline = hb_float
        except Exception:
            pass

        if hormuz_baseline and hormuz_baseline > 0:
            transit_drop_pct = max(0.0, (hormuz_baseline - hormuz_transits) / hormuz_baseline)
            hormuz_x_drop = round(hormuz_news * transit_drop_pct * 100.0, 3)
        else:
            hormuz_x_drop = 0.0

        sanctions_x_dark = round(sanctions_7d * math.log1p(max(0, new_ais_gaps)), 3)

        return {
            "news_event_count_24h": count_24h,
            "news_max_rank_24h": max_rank_24h,
            "news_net_impact_1d": round(net_1d, 4),
            "news_net_impact_7d": round(net_7d, 4),
            "news_supply_risk_score": round(supply_risk, 4),
            "news_sanctions_pressure_7d": round(sanctions_7d, 4),
            "news_opec_signal_7d": round(opec_7d, 4),
            "news_hormuz_x_transit_drop": hormuz_x_drop,
            "news_sanctions_x_dark_fleet": sanctions_x_dark,
        }

