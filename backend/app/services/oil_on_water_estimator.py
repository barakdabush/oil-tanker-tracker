"""Periodically estimate global oil on water and store a snapshot (app/utils/oil_on_water.py)."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import and_, select

from app.config import settings
from app.database import async_session
from app.models import AISGap, OilOnWaterSnapshot, Vessel
from app.utils.oil_on_water import FleetVessel, OilOnWaterEstimate, estimate_oil_on_water
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

SNAPSHOT_INTERVAL_SECONDS = 30 * 60
STARTUP_DELAY_SECONDS = 120


class OilOnWaterEstimator:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.snapshot()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Oil-on-water estimate failed: {e}")
            await asyncio.sleep(SNAPSHOT_INTERVAL_SECONDS)

    async def compute(self, session, now: datetime | None = None) -> OilOnWaterEstimate:
        now = now or datetime.now(timezone.utc)
        rows = (
            await session.execute(
                select(
                    Vessel.mmsi,
                    Vessel.length,
                    Vessel.beam,
                    Vessel.dwt,
                    Vessel.draft,
                    Vessel.own_empty_draft,
                    Vessel.own_full_draft,
                    Vessel.cargo_status,
                    Vessel.operational_state,
                    Vessel.last_seen,
                    Vessel.eta,
                    Vessel.superseded_by_mmsi,
                ).where(
                    and_(
                        Vessel.ship_type.in_(settings.AIS_TANKER_TYPES),
                        commercial_tanker_filter(Vessel),
                        Vessel.last_seen.isnot(None),
                    )
                )
            )
        ).all()
        gap_status = {
            r.mmsi: r.status
            for r in (
                await session.execute(
                    select(AISGap.mmsi, AISGap.status).where(
                        AISGap.gap_end.is_(None),
                        AISGap.status.in_(["dark", "extended_dark", "out_of_coverage"]),
                    )
                )
            ).all()
        }
        tracked = {r.mmsi for r in rows}
        # A new record can lack its size until the ship sends it; the old one has it
        old_records = {r.superseded_by_mmsi: r for r in rows if r.superseded_by_mmsi and (r.length or r.dwt)}
        sizes = {r.mmsi: r if r.length or r.dwt else old_records.get(r.mmsi, r) for r in rows}
        fleet = [
            FleetVessel(
                mmsi=r.mmsi,
                length_m=sizes[r.mmsi].length,
                beam_m=sizes[r.mmsi].beam,
                dwt=sizes[r.mmsi].dwt,
                draft_m=r.draft,
                own_empty_draft=r.own_empty_draft,
                own_full_draft=r.own_full_draft,
                cargo_status=r.cargo_status,
                operational_state=r.operational_state,
                age_hours=(now - r.last_seen).total_seconds() / 3600.0,
                gap_status=gap_status.get(r.mmsi),
                eta_hours_ahead=((r.eta - now).total_seconds() / 3600.0) if r.eta else None,
                superseded=r.superseded_by_mmsi in tracked,
            )
            for r in rows
        ]
        return estimate_oil_on_water(fleet)

    async def snapshot(self) -> OilOnWaterEstimate:
        started = time.time()
        now = datetime.now(timezone.utc)
        async with async_session() as session:
            est = await self.compute(session, now)
            session.add(
                OilOnWaterSnapshot(
                    time=now,
                    total_bbl=est.total_bbl,
                    low_bbl=est.low_bbl,
                    high_bbl=est.high_bbl,
                    ships_counted=est.ships_counted,
                    ships_live=est.ships_live,
                    ships_carried=est.ships_carried,
                    ships_expired=est.ships_expired,
                    untracked_extrapolated_bbl=est.untracked_extrapolated_bbl,
                    detail=est.as_dict(),
                )
            )
            await session.commit()
        logger.info(
            f"Oil on water: {est.total_bbl / 1e6:,.0f}M bbl "
            f"({est.low_bbl / 1e6:,.0f}-{est.high_bbl / 1e6:,.0f}M) on {est.ships_counted} ships "
            f"({est.ships_live} live, {est.ships_carried} carried, {est.ships_expired} expired); left out {est.ships_superseded} older records "
            f"of the same ships with {est.superseded_bbl / 1e6:,.1f}M bbl, "
            f"in {time.time() - started:.1f}s"
        )
        return est
