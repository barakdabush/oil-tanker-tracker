"""Read vessels' `vessel_state_history` intervals for port-call grouping."""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import and_, or_, select

from app.models import VesselStateHistory
from app.utils.port_calls import StateInterval


async def load_state_intervals(session, mmsis: list[int], since: datetime) -> dict[int, list[StateInterval]]:
    """`{mmsi: intervals}` for intervals still open or ended at or after `since`."""
    rows = (
        await session.execute(
            select(
                VesselStateHistory.mmsi,
                VesselStateHistory.state,
                VesselStateHistory.port_id,
                VesselStateHistory.started_at,
                VesselStateHistory.ended_at,
            ).where(
                and_(
                    VesselStateHistory.mmsi.in_(mmsis),
                    or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at >= since),
                )
            )
        )
    ).all()
    out: dict[int, list[StateInterval]] = defaultdict(list)
    for mmsi, state, port_id, started_at, ended_at in rows:
        out[mmsi].append(StateInterval(state, port_id, started_at, ended_at))
    return out
