"""Read vessels' `vessel_state_history` intervals, for port calls and for the time that a ship lies in one place."""

from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select

from app.models import VesselStateHistory
from app.utils.port_calls import StateInterval
from app.utils.port_clock import lying_since

MAX_STAY = timedelta(days=60)  # How far back the start of a stay is looked for
_SHIPS_AT_ONCE = 300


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
                VesselStateHistory.start_lat,
                VesselStateHistory.start_lon,
                VesselStateHistory.cargo_status,
            ).where(
                and_(
                    VesselStateHistory.mmsi.in_(mmsis),
                    or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at >= since),
                )
            )
        )
    ).all()
    out: dict[int, list[StateInterval]] = defaultdict(list)
    for mmsi, *interval in rows:
        out[mmsi].append(StateInterval(*interval))
    return out


async def load_lying_since(session, stays: dict[int, StateInterval]) -> dict[int, datetime]:
    """`{mmsi: when its clock started}` for the stay that is given for every ship."""
    found: dict[int, datetime] = {}
    mmsis = sorted(stays)
    for i in range(0, len(mmsis), _SHIPS_AT_ONCE):
        chunk = mmsis[i : i + _SHIPS_AT_ONCE]
        history = await load_state_intervals(session, chunk, min(stays[mmsi].started_at for mmsi in chunk) - MAX_STAY)
        for mmsi in chunk:
            stay = stays[mmsi]
            before = [interval for interval in history.get(mmsi, ()) if interval.started_at < stay.started_at]
            found[mmsi] = lying_since([*sorted(before, key=lambda interval: interval.started_at), stay])
    return found
