"""Ships heading to each port, and the daily record of how many there were.

`port_inbound_daily` gets one row per port per UTC day, zero included, so a missing row
means "not recorded". The last run of the day wins, matching the end-of-day snapshot in
`port_daily_stats`. Nothing before the first run can be rebuilt.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import Port, PortInboundDaily, UnlocodePort, Vessel, VesselSchedule
from app.services.ship_records import is_latest_record
from app.utils.port_calls import IN_PORT_STATES
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
# Let the schedule evaluator run first after a restart
STARTUP_DELAY_SECONDS = 5 * 60
LIVE_RECENCY = timedelta(hours=48)
NOT_INBOUND_STATUSES = ("arrived", "stale_eta", "for_orders", "unmapped")


def _inbound(query: Select, now: datetime) -> Select:
    """Restrict a query over vessels to ships not in any port, with a resolved destination port."""
    return (
        query.join(VesselSchedule, VesselSchedule.mmsi == Vessel.mmsi)
        .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
        .where(
            VesselSchedule.schedule_status.notin_(NOT_INBOUND_STATUSES),
            or_(Vessel.operational_state.is_(None), Vessel.operational_state.notin_(IN_PORT_STATES)),
            Vessel.last_seen >= now - LIVE_RECENCY,
            commercial_tanker_filter(Vessel),
            is_latest_record(Vessel),
        )
    )


async def vessels_inbound(db: AsyncSession, port_id: int, now: datetime) -> list[Vessel]:
    query = _inbound(select(Vessel), now).where(UnlocodePort.oil_port_id == port_id)
    return list((await db.execute(query)).scalars().all())


async def record_inbound_counts(db: AsyncSession, now: datetime) -> int:
    counts_query = _inbound(
        select(UnlocodePort.oil_port_id, func.count()).select_from(Vessel), now
    ).where(UnlocodePort.oil_port_id.isnot(None))
    counts = dict((await db.execute(counts_query.group_by(UnlocodePort.oil_port_id))).all())
    port_ids = (await db.execute(select(Port.id))).scalars().all()
    if not port_ids:
        return 0

    stmt = pg_insert(PortInboundDaily).values(
        [
            {"port_id": port_id, "stat_date": now.date(), "inbound_count": counts.get(port_id, 0), "updated_at": now}
            for port_id in port_ids
        ]
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["port_id", "stat_date"],
            set_={"inbound_count": stmt.excluded.inbound_count, "updated_at": stmt.excluded.updated_at},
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
