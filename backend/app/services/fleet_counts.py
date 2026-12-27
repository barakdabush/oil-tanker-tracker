"""Counts of the ships that are shown, for every screen and text that names them."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AISGap, CargoEvent, STSEvent, Vessel
from app.schemas import FleetStatus
from app.services.ship_records import is_latest_record, of_shown_ship
from app.utils.port_zones import commercial_tanker_filter


async def load_fleet_status(db: AsyncSession) -> FleetStatus:
    """Each ship counts once. River barges and small craft are left out."""
    fleet = (
        await db.execute(
            select(
                func.count().label("total_vessels"),
                func.count().filter(Vessel.last_speed > 3).label("in_transit"),
                func.count().filter(Vessel.last_speed <= 1).label("at_port"),
                func.count().filter(Vessel.cargo_status == "laden").label("loaded"),
                func.count().filter(Vessel.cargo_status == "ballast").label("ballast"),
            ).where(commercial_tanker_filter(Vessel), is_latest_record(Vessel))
        )
    ).one()
    silent = (
        await db.execute(
            select(
                func.count().filter(AISGap.status.in_(["dark", "extended_dark"])).label("currently_dark"),
                func.count().filter(AISGap.status == "out_of_coverage").label("out_of_range"),
            ).where(AISGap.gap_end.is_(None), of_shown_ship(AISGap.mmsi))
        )
    ).one()
    return FleetStatus(**fleet._mapping, **silent._mapping)


async def count_ongoing_sts(db: AsyncSession) -> int:
    query = select(func.count()).where(
        STSEvent.status.in_(["detected", "ongoing"]),
        STSEvent.end_time.is_(None),
        of_shown_ship(STSEvent.vessel_a_mmsi),
        of_shown_ship(STSEvent.vessel_b_mmsi),
    )
    return (await db.execute(query)).scalar() or 0


async def load_cargo_moved(db: AsyncSession, since: datetime) -> tuple[int, float]:
    """``(port calls with cargo, barrels loaded and unloaded)``."""
    query = select(func.count(), func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0)).where(
        and_(CargoEvent.created_at > since, of_shown_ship(CargoEvent.mmsi))
    )
    events, barrels = (await db.execute(query)).one()
    return events, float(barrels)
