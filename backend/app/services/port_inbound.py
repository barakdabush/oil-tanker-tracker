"""Ships on their way to each port, and their average number per UTC day.

A ship is on its way ("coming") when it reports the port as its destination, was heard in the last
48 hours, is in no port or anchorage, and is not lying still near the port already. It needs no ETA. With an old
ETA it counts only while it moves: a ship that lies still probably kept the destination of its last voyage.

The count runs every 10 minutes and is added to `port_inbound_daily`, so that a day is an average and not the
count of one moment. Past destinations are not stored: days before the first run cannot be rebuilt.
A port without a destination code (app/services/port_code_links.py) has no rows: its ships are unknown, not zero.
The same holds for 0 ships to a port that we do not hear: we then miss the last part of every voyage to it.
"""

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import Select, and_, delete, func, not_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import PortInboundDaily, UnlocodePort, Vessel, VesselSchedule
from app.services.port_reception import LIVE_RECENCY, silent_ports_now
from app.services.schedule_evaluator import ARRIVED_RADIUS_KM
from app.services.sea_router import KM_PER_NM
from app.services.ship_records import is_latest_record
from app.utils.port_calls import IN_PORT_STATES
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
# Let the schedule evaluator run first after a restart
STARTUP_DELAY_SECONDS = 5 * 60
UNDER_WAY_KNOTS = 3.0  # As in the vessel state classifier


def _on_the_way():
    """Conditions on the schedule and the last report of a ship with a known destination port."""
    status = VesselSchedule.schedule_status
    # Such a ship can have gone silent at berth or at anchor, so that its state is "dark" and not "in port"
    lies_at_the_port = and_(
        func.coalesce(Vessel.last_speed, UNDER_WAY_KNOTS + 1) <= UNDER_WAY_KNOTS,
        func.coalesce(VesselSchedule.remaining_distance_nm * KM_PER_NM, ARRIVED_RADIUS_KM + 1) <= ARRIVED_RADIUS_KM,
    )
    return and_(
        status.notin_(("arrived", "for_orders")),
        or_(status != "stale_eta", Vessel.last_speed > UNDER_WAY_KNOTS),
        not_(lies_at_the_port),
    )


def _inbound(query: Select, now: datetime) -> Select:
    """Restrict a query over vessels to ships on their way to a resolved destination port."""
    return (
        query.join(VesselSchedule, VesselSchedule.mmsi == Vessel.mmsi)
        .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
        .where(
            _on_the_way(),
            or_(Vessel.operational_state.is_(None), Vessel.operational_state.notin_(IN_PORT_STATES)),
            Vessel.last_seen >= now - LIVE_RECENCY,
            commercial_tanker_filter(Vessel),
            is_latest_record(Vessel),
        )
    )


async def has_destination_code(db: AsyncSession, port_id: int) -> bool:
    """Without a code no ship can be matched to the port, so the number of ships coming is unknown."""
    query = select(UnlocodePort.locode).where(UnlocodePort.oil_port_id == port_id).limit(1)
    return (await db.execute(query)).first() is not None


async def vessels_inbound(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    query = _inbound(select(Vessel), now).where(UnlocodePort.oil_port_id == port_id)
    return list((await db.execute(query)).scalars().all())


async def record_inbound_counts(db: AsyncSession, now: datetime) -> int:
    """Add this moment's count of every port with a destination code to its day. Returns the number of ports.

    A run in which a port is unknown is left out, so a day with too few runs becomes unknown.
    """
    counts_query = _inbound(
        select(UnlocodePort.oil_port_id, func.count()).select_from(Vessel), now
    ).where(UnlocodePort.oil_port_id.isnot(None))
    counts = dict((await db.execute(counts_query.group_by(UnlocodePort.oil_port_id))).all())
    linked_ports = select(UnlocodePort.oil_port_id).where(UnlocodePort.oil_port_id.isnot(None)).distinct()
    port_ids = (await db.execute(linked_ports)).scalars().all()
    day = now.astimezone(timezone.utc).date()
    unknown = await silent_ports_now(db, set(port_ids) - counts.keys(), now)
    # Nothing was heard there for 48 hours, so the zeros counted earlier today are unknown too
    await db.execute(delete(PortInboundDaily).where(
        PortInboundDaily.port_id.in_(unknown), PortInboundDaily.stat_date == day, PortInboundDaily.inbound_sum == 0,
    ))
    port_ids = [port_id for port_id in port_ids if port_id not in unknown]
    if not port_ids:
        await db.commit()
        return 0

    rows = []
    for port_id in port_ids:
        count = counts.get(port_id, 0)
        rows.append({
            "port_id": port_id, "stat_date": day, "inbound_count": count, "inbound_sum": count, "run_count": 1,
            "updated_at": now,
        })
    stmt = pg_insert(PortInboundDaily).values(rows)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["port_id", "stat_date"],
            set_={
                "inbound_count": stmt.excluded.inbound_count,
                "inbound_sum": PortInboundDaily.inbound_sum + stmt.excluded.inbound_sum,
                "run_count": PortInboundDaily.run_count + 1,
                "updated_at": stmt.excluded.updated_at,
            },
        )
    )
    await db.commit()
    return len(port_ids)


class PortInboundRecorder:
    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                async with async_session() as session:
                    await record_inbound_counts(session, datetime.now(timezone.utc))
            except Exception:
                logger.exception("Recording inbound port counts failed")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)
