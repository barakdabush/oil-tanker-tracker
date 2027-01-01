"""Replace stored port calls that the rules of today make differently: two halves of one stay, or other drafts."""

from __future__ import annotations

from typing import Optional

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CargoEvent, DataRepairUndo, PortCall
from app.utils.port_calls import PortCall as CallWindow


async def _keep_old(session: AsyncSession, table: str, row) -> None:
    values = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    old = {k: v if v is None or isinstance(v, (int, float)) else str(v) for k, v in values.items()}
    await session.execute(
        insert(DataRepairUndo).values(table_name=table, row_key=str(row.id), old_values=old).on_conflict_do_nothing()
    )


async def replace_calls(
    session: AsyncSession, stored: list[PortCall], call: CallWindow, draft_in: Optional[float],
    draft_out: Optional[float], outcome: str, event: Optional[CargoEvent], unlinked: list,
) -> bool:
    """Make one row of ``stored``, with ``event`` as its cargo. False when that would change nothing, or lose drafts.

    ``unlinked``: ids of events of this visit that no call links to. ``event`` takes their place.
    """
    keep = next((row for row in stored if row.arrival_time == call.arrival_time), stored[0])
    new = (call.arrival_time, call.departure_time, draft_in, draft_out, outcome)
    if len(stored) == 1 and (keep.arrival_time, keep.departure_time, keep.draft_in, keep.draft_out, keep.outcome) == new:
        return False
    if draft_in is None and draft_out is None and any(row.draft_in or row.draft_out for row in stored):
        return False  # The positions are gone: what is stored is all that is left
    cargo = [row for row in stored if row.cargo_event_id]
    if any(row.draft_in is None and row.draft_out is None for row in cargo):
        return False  # Cargo of the older detector: no drafts to judge it by
    if cargo and event is None and (draft_in is None or draft_out is None):
        return False  # Unknown drafts do not show that the stored cargo is wrong
    for row in stored:
        await _keep_old(session, "joined_port_calls", row)
        old_event = row.cargo_event_id and await session.get(CargoEvent, row.cargo_event_id)
        row.cargo_event_id = None
        if old_event:
            await _keep_old(session, "joined_cargo_events", old_event)
            await session.flush([row])
            await session.delete(old_event)
        if row is not keep:
            await session.delete(row)
    await session.flush()  # Frees the arrival time that the kept row may take
    keep.arrival_time, keep.berth_start, keep.departure_time = call.arrival_time, call.berth_start, call.departure_time
    keep.draft_in, keep.draft_out, keep.outcome = draft_in, draft_out, outcome
    if event is not None:
        for event_id in unlinked:
            old_event = await session.get(CargoEvent, event_id)
            await _keep_old(session, "joined_cargo_events", old_event)
            await session.delete(old_event)
        session.add(event)
        await session.flush([event])
        keep.cargo_event_id = event.id
    return True
