"""One event per meeting: join repeat recordings of the same two ships.

The detector closes a recording when two ships are out of contact for an hour, so one long meeting
can be stored as several rows. Rows are never deleted: ``STSEvent.meeting_id`` points each one to
the first row of its meeting, and every reader gets the joined event under that first id.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import STSEvent, Vessel
from app.schemas import STSEventResponse
from app.schemas.alert import STSMeetingTime
from app.services.ais_tracks import load_track
from app.utils.sts_rejoin import stayed_together

logger = logging.getLogger(__name__)

_CHECKS_PER_RUN = 100  # Each one reads two tracks
_RECHECK = timedelta(days=3)  # A new MMSI can be linked to its ship after the meeting was stored
_EDGE = timedelta(hours=1)


class ShipLinks:
    """Which MMSIs surely belong to one ship."""

    def __init__(self, latest: dict[int, int]):
        self._latest = latest
        self._records: dict[int, list[int]] = defaultdict(list)
        for old, new in latest.items():
            self._records[new].append(old)

    def ship(self, mmsi: int) -> int:
        """The same number for every MMSI of one ship."""
        return self._latest.get(mmsi, mmsi)

    def mmsis(self, mmsi: int) -> tuple[int, ...]:
        ship = self.ship(mmsi)
        return (ship, *self._records.get(ship, ()))

    def pair(self, event) -> frozenset[int]:
        return frozenset((self.ship(event.vessel_a_mmsi), self.ship(event.vessel_b_mmsi)))


async def load_ship_links(session: AsyncSession) -> ShipLinks:
    rows = await session.execute(
        select(Vessel.mmsi, Vessel.superseded_by_mmsi).where(
            Vessel.superseded_by_mmsi.isnot(None), Vessel.superseded_surely.is_(True)
        )
    )
    return ShipLinks({row.mmsi: row.superseded_by_mmsi for row in rows.all()})


async def _were_together(session: AsyncSession, links: ShipLinks, earlier, later, since: datetime) -> bool:
    tracks = [
        await load_track(session, links.mmsis(mmsi), since - _EDGE, later.start_time + _EDGE)
        for mmsi in (earlier.vessel_a_mmsi, earlier.vessel_b_mmsi)
    ]
    return stayed_together(*tracks, since, later.start_time)


async def join_repeat_meetings(session: AsyncSession, limit: int = _CHECKS_PER_RUN) -> int:
    """Check ended rows that were not checked yet, oldest first. Returns how many joined an earlier one."""
    links = await load_ship_links(session)
    columns = (
        STSEvent.id, STSEvent.vessel_a_mmsi, STSEvent.vessel_b_mmsi, STSEvent.start_time, STSEvent.end_time, STSEvent.meeting_id,
    )
    rows = (
        await session.execute(
            select(*columns)
            .where(STSEvent.status != "dismissed", STSEvent.end_time.isnot(None))
            .order_by(STSEvent.start_time.asc(), STSEvent.id)
        )
    ).all()
    recent = datetime.now(timezone.utc) - _RECHECK
    longest_break = timedelta(hours=settings.STS_REJOIN_MAX_GAP_HOURS)
    meeting = {row.id: row.meeting_id for row in rows}
    last: dict[frozenset[int], tuple] = {}
    alone: list[UUID] = []
    joined = checks = 0
    for row in rows:
        pair = links.pair(row)
        earlier, until = last.get(pair, (None, None))
        last[pair] = (row, max(until or row.end_time, row.end_time))
        if meeting[row.id] is not None and (meeting[row.id] != row.id or row.end_time < recent):
            continue
        if earlier is not None and row.start_time - until <= longest_break:
            if checks >= limit:
                break  # Later rows could belong to this one, so they wait too
            checks += 1
            if await _were_together(session, links, earlier, row, until):
                first = meeting[earlier.id] or earlier.id
                members = or_(STSEvent.id == row.id, STSEvent.meeting_id == row.id)
                # Assess the whole meeting again; the later rows no longer carry an amount of their own
                await session.execute(
                    update(STSEvent).where(members).values(
                        meeting_id=first, estimated_volume_barrels=None,
                        draft_basis=None,  # If the first row is ever deleted, these are assessed afresh
                    )
                )
                await session.execute(update(STSEvent).where(STSEvent.id == first).values(draft_basis=None))
                meeting.update({key: first for key, value in meeting.items() if key == row.id or value == row.id})
                joined += 1
                continue
        if meeting[row.id] is None:
            meeting[row.id] = row.id
            alone.append(row.id)
    for start in range(0, len(alone), 1000):
        batch = alone[start : start + 1000]
        await session.execute(update(STSEvent).where(STSEvent.id.in_(batch)).values(meeting_id=STSEvent.id))
    if joined:
        logger.info(f"{joined} STS recordings joined to an earlier one of the same two ships")
    return joined


async def load_recordings(session: AsyncSession, first_ids: Iterable[UUID]) -> dict[UUID, list[STSEvent]]:
    """``{first id: every stored row of that meeting, oldest first}``."""
    ids = list(first_ids)
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(STSEvent)
            .where(or_(STSEvent.id.in_(ids), STSEvent.meeting_id.in_(ids)), STSEvent.status != "dismissed")
            .order_by(STSEvent.start_time.asc())
        )
    ).scalars().all()
    found: dict[UUID, list[STSEvent]] = defaultdict(list)
    for row in rows:
        found[row.meeting_id or row.id].append(row)
    return found


def group_recordings(rows: Iterable, links: ShipLinks) -> dict[UUID, list]:
    """``{event id: its recordings, oldest first}``.

    A recording that was not checked yet (still open, or ended since the last scan) belongs to the
    pair's latest event when it began within the longest break that the check itself allows.
    """
    longest_break = timedelta(hours=settings.STS_REJOIN_MAX_GAP_HOURS)
    groups: dict[UUID, list] = {}
    latest: dict[frozenset[int], UUID] = {}
    for row in sorted(rows, key=lambda r: r.start_time):
        pair, event_id = links.pair(row), row.meeting_id
        if event_id is None:
            earlier = latest.get(pair)
            until = meeting_end(groups[earlier]) if earlier else None
            repeats = earlier is not None and (until is None or row.start_time - until <= longest_break)
            event_id = earlier if repeats else row.id
        groups.setdefault(event_id, []).append(row)
        latest[pair] = event_id
    return groups


async def load_earlier_events(session: AsyncSession, unchecked: Sequence, links: ShipLinks) -> set[UUID]:
    """Ids of checked events that recordings not checked yet may belong to."""
    if not unchecked:
        return set()
    mmsis = {m for row in unchecked for own in (row.vessel_a_mmsi, row.vessel_b_mmsi) for m in links.mmsis(own)}
    since = min(row.start_time for row in unchecked) - timedelta(hours=settings.STS_REJOIN_MAX_GAP_HOURS)
    found = await session.execute(
        select(STSEvent.meeting_id).where(
            STSEvent.meeting_id.isnot(None), STSEvent.end_time >= since, STSEvent.status != "dismissed",
            STSEvent.vessel_a_mmsi.in_(mmsis), STSEvent.vessel_b_mmsi.in_(mmsis),
        )
    )
    return set(found.scalars().all())


def meeting_end(rows: Sequence) -> Optional[datetime]:
    ends = [row.end_time for row in rows]
    return None if None in ends else max(ends)


def combine_recordings(first_id: UUID, rows: Sequence) -> STSEventResponse:
    """One event for the whole meeting. The first row holds the evidence for all of them."""
    event = STSEventResponse.model_validate(next((row for row in rows if row.id == first_id), rows[0])).model_copy()
    if len(rows) == 1:
        return event
    event.start_time = rows[0].start_time
    event.end_time = meeting_end(rows)
    statuses = {row.status for row in rows}
    event.status = next((status for status in ("confirmed", "ongoing") if status in statuses), event.status)
    event.confidence = max((row.confidence for row in rows if row.confidence is not None), default=None)
    event.sanctioned_vessel = True if any(row.sanctioned_vessel for row in rows) else event.sanctioned_vessel
    event.meetings = [STSMeetingTime(start_time=row.start_time, end_time=row.end_time) for row in rows]
    return event


async def load_joined_event(session: AsyncSession, event_id: UUID) -> Optional[STSEventResponse]:
    """The whole meeting behind any of its stored ids, so that old links keep working."""
    row = await session.get(STSEvent, event_id)
    if row is None or row.status == "dismissed":
        return STSEventResponse.model_validate(row) if row else None
    links = await load_ship_links(session)
    a, b = links.mmsis(row.vessel_a_mmsi), links.mmsis(row.vessel_b_mmsi)
    of_pair = or_(
        STSEvent.vessel_a_mmsi.in_(a) & STSEvent.vessel_b_mmsi.in_(b),
        STSEvent.vessel_a_mmsi.in_(b) & STSEvent.vessel_b_mmsi.in_(a),
    )
    rows = (await session.execute(select(STSEvent).where(of_pair, STSEvent.status != "dismissed"))).scalars().all()
    for first_id, recordings in group_recordings(rows, links).items():
        if any(recording.id == event_id for recording in recordings):
            return combine_recordings(first_id, recordings)
    return STSEventResponse.model_validate(row)


async def find_stored_event(
    session: AsyncSession, mmsis: Sequence[int], partner: int, start: datetime, end: datetime
) -> Optional[STSEventResponse]:
    """The assessed event of these two ships during that time, if the detector recorded one."""
    a, b = STSEvent.vessel_a_mmsi, STSEvent.vessel_b_mmsi
    recorded = (
        await session.execute(
            select(STSEvent.id)
            .where(
                or_(a.in_(mmsis) & (b == partner), b.in_(mmsis) & (a == partner)),
                STSEvent.start_time <= end, STSEvent.end_time >= start, STSEvent.status != "dismissed",
            )
            .order_by(STSEvent.start_time.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    event = await load_joined_event(session, recorded) if recorded else None
    return event if event and event.draft_basis else None
