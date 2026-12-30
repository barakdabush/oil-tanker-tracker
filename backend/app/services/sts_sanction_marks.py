"""Mark earlier ship-to-ship events of ships that are on the UK list.

The detector marks an event when the meeting ends, with the lists of that moment. A list that we began to hold
later, or that names a ship days after its date, would leave earlier events unmarked. Only events after the day
that the ship was put on the list are marked. The US file has no such day, so it changes nothing here.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone

from sqlalchemy import func, or_, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import DataRepairUndo, STSEvent, UkSanctionedVessel, Vessel, VesselIdentity
from app.services.hull_identity import load_hull
from app.services.sanctions import find_hull_listings
from app.services.sanctions_lists import UK

_NOT_MARKED = (STSEvent.sanctioned_vessel.isnot(True), STSEvent.status != "dismissed")


async def _surely_listed_ships(session: AsyncSession) -> dict[int, date]:
    """``{mmsi: day it was put on the list}`` of ships in events that are not marked."""
    listed = select(UkSanctionedVessel.imo).where(UkSanctionedVessel.imo.isnot(None))
    query = select(Vessel).where(
        Vessel.mmsi.in_(
            union(select(STSEvent.vessel_a_mmsi).where(*_NOT_MARKED), select(STSEvent.vessel_b_mmsi).where(*_NOT_MARKED))
        ),
        or_(
            Vessel.imo.in_(listed),
            Vessel.mmsi.in_(select(VesselIdentity.mmsi).where(VesselIdentity.imo.in_(listed))),
        ),
    )
    since = {}
    for vessel in (await session.execute(query)).scalars().all():
        match = (await find_hull_listings(session, vessel, await load_hull(session, vessel))).get(UK)
        if match and match.certain and match.listed_since:
            since[vessel.mmsi] = match.listed_since
    return since


async def mark_earlier_meetings(session: AsyncSession) -> int:
    """Returns how many events were marked. Their old values are kept in `data_repair_undo`."""
    marked = 0
    for mmsi, day in (await _surely_listed_ships(session)).items():
        listed_at = datetime.combine(day, time.min, timezone.utc)
        query = select(STSEvent).where(
            *_NOT_MARKED,
            or_(STSEvent.vessel_a_mmsi == mmsi, STSEvent.vessel_b_mmsi == mmsi),
            func.coalesce(STSEvent.end_time, STSEvent.start_time) >= listed_at,
        )
        for event in (await session.execute(query)).scalars().all():
            old = {"sanctioned_vessel": event.sanctioned_vessel, "confidence": event.confidence}
            await session.execute(
                insert(DataRepairUndo)
                .values(table_name="sts_events", row_key=str(event.id), old_values=old)
                .on_conflict_do_nothing()
            )
            event.sanctioned_vessel = True
            if event.confidence is not None:  # As the detector does. The status never depends on a sanction
                event.confidence = round(min(event.confidence + settings.STS_SANCTION_CONFIDENCE, 1.0), 2)
            marked += 1
        await session.flush()
    return marked
