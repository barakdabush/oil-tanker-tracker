"""Periodically estimate barrels moved per day and store it (app/utils/oil_flow.py)."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, desc, select, text

from app.config import settings
from app.database import async_session
from app.models import OilFlowEstimate, OilOnWaterSnapshot, Vessel
from app.utils.oil_flow import WINDOW_DAYS, FlowEstimate, ShipSpec, band_of_class, estimate_flow
from app.utils.oil_on_water import OCEAN_MIN_DWT, OCEAN_MIN_LENGTH_M
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 6 * 3600
STARTUP_DELAY_SECONDS = 300
SERIES_DAYS = 45  # observed daily loads/discharges shown, ending yesterday
STOCK_MAX_AGE = timedelta(hours=6)  # an older oil-on-water snapshot means that estimator is stuck

# Last reported draft per ship per UTC day. Positions carry the latest static draft.
DAILY_DRAFTS_SQL = text(
    """
    SELECT p.mmsi,
           (p.time AT TIME ZONE 'UTC')::date AS day,
           (array_agg(p.draft ORDER BY p.time DESC))[1] AS draft
    FROM vessel_positions p
    WHERE p.time >= :since AND p.time < :until
      AND p.draft IS NOT NULL
      AND p.mmsi = ANY(CAST(:mmsis AS bigint[]))
    GROUP BY 1, 2
    """
)


class OilFlowEstimator:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.snapshot()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Oil flow estimate failed: {e}")
            await asyncio.sleep(INTERVAL_SECONDS)

    async def compute(self, session, now: datetime | None = None) -> FlowEstimate:
        now = now or datetime.now(timezone.utc)
        window_end = now.date() - timedelta(days=1)  # last completed UTC day
        series_start = window_end - timedelta(days=max(SERIES_DAYS, WINDOW_DAYS) - 1)
        since = datetime.combine(series_start - timedelta(days=7), datetime.min.time(), tzinfo=timezone.utc)
        until = datetime.combine(window_end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)

        vessels = (
            await session.execute(
                select(
                    Vessel.mmsi, Vessel.length, Vessel.beam, Vessel.dwt, Vessel.own_empty_draft, Vessel.own_full_draft,
                    Vessel.superseded_by_mmsi,
                ).where(
                    and_(
                        Vessel.ship_type.in_(settings.AIS_TANKER_TYPES),
                        commercial_tanker_filter(Vessel),
                        Vessel.last_seen >= since,
                    )
                )
            )
        ).all()
        specs = {
            r.mmsi: ShipSpec(r.mmsi, r.length, r.beam, r.dwt, r.own_empty_draft, r.own_full_draft)
            for r in vessels
            if (r.length or 0) >= OCEAN_MIN_LENGTH_M or (r.dwt or 0) >= OCEAN_MIN_DWT
        }
        # One series per ship: what it reported under an old MMSI belongs to the record heard last
        ship_of = {r.mmsi: r.superseded_by_mmsi for r in vessels if r.superseded_by_mmsi in specs and r.mmsi in specs}
        daily: dict[int, dict] = {m: {} for m in specs if m not in ship_of}
        if specs:
            rows = (
                await session.execute(
                    DAILY_DRAFTS_SQL, {"since": since, "until": until, "mmsis": list(specs)}
                )
            ).all()
            for r in sorted(rows, key=lambda r: r.mmsi not in ship_of):  # On a shared day the record heard last wins
                daily[ship_of.get(r.mmsi, r.mmsi)][r.day] = r.draft

        stock = (
            await session.execute(select(OilOnWaterSnapshot).order_by(desc(OilOnWaterSnapshot.time)).limit(1))
        ).scalar_one_or_none()
        if stock is not None and now - stock.time > STOCK_MAX_AGE:
            logger.warning(f"Oil flow: latest oil-on-water snapshot is from {stock.time}; flow not published")
            stock = None
        band_share: dict[str, float] = {}
        for cls, b in ((stock.detail or {}).get("by_class") or {}).items() if stock else ():
            band = band_of_class(cls)
            band_share[band] = band_share.get(band, 0.0) + float(b.get("bbl", 0.0))
        return estimate_flow(
            [(specs[m], sorted(daily[m].items())) for m in daily],
            window_end=window_end,
            series_start=series_start,
            stock_bbl=stock.total_bbl if stock else None,
            stock_low_bbl=stock.low_bbl if stock else None,
            stock_high_bbl=stock.high_bbl if stock else None,
            stock_band_share=band_share or None,
            stock_as_of=stock.time.isoformat() if stock else None,
        )

    async def snapshot(self) -> FlowEstimate:
        started = time.time()
        now = datetime.now(timezone.utc)
        async with async_session() as session:
            est = await self.compute(session, now)
            d = est.as_dict()
            session.add(
                OilFlowEstimate(
                    time=now,
                    flow_bbl_d=est.flow_bbl_d,
                    flow_low_bbl_d=est.flow_low_bbl_d,
                    flow_high_bbl_d=est.flow_high_bbl_d,
                    turnover_per_day=d["turnover_per_day"],
                    well_observed_ships=est.turnover.ships,
                    observed_loads_bbl_d=d["observed_loads_bbl_d"],
                    detail=d,
                )
            )
            await session.commit()
        flow = f"{est.flow_bbl_d / 1e6:,.1f}M bbl/d" if est.flow_bbl_d else "not published"
        logger.info(
            f"Oil flow: {flow}; turnover from {est.turnover.ships} well-observed ships; "
            f"observed loads {d['observed_loads_bbl_d'] / 1e6:,.1f}M bbl/d in {time.time() - started:.1f}s"
        )
        return est
