"""Database evidence for an STS encounter: headings and drafts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import settings
from app.models import STSEvent, Vessel, VesselPosition
from app.services.draft_repair import drafts_are_repaired
from app.services.draft_sharing import MeetingBook, ShipChange, load_meeting_book, ship_change
from app.services.sts_meetings import ShipLinks, join_repeat_meetings, load_recordings, meeting_end
from app.types.sts import CargoAssessment
from app.utils.journey import valid_drafts
from app.utils.shared_draft import Meeting
from app.utils.sts_cargo import assess_cargo

_BOOK_LEAD = timedelta(days=30)  # Meetings linked to an event can reach back this far


async def latest_headings(session: AsyncSession, mmsis: Sequence[int], now: datetime) -> dict[int, float]:
    """Newest recent true heading per vessel."""
    if not mmsis:
        return {}
    rows = (
        await session.execute(
            select(VesselPosition.mmsi, VesselPosition.heading)
            .where(
                VesselPosition.mmsi.in_(mmsis),
                VesselPosition.time >= now - timedelta(minutes=settings.STS_HEADING_MAX_AGE_MIN),
                VesselPosition.heading.isnot(None),
                VesselPosition.heading < 360,
            )
            .order_by(VesselPosition.time.asc())
        )
    ).all()
    return {int(r.mmsi): float(r.heading) for r in rows}


async def headings_between(session: AsyncSession, mmsi: int, start: datetime, end: datetime) -> list[float]:
    rows = (
        await session.execute(
            select(VesselPosition.heading).where(
                VesselPosition.mmsi == mmsi,
                VesselPosition.time.between(start, end),
                VesselPosition.heading.isnot(None),
            )
        )
    ).all()
    return [float(r.heading) for r in rows]


async def draft_change(
    session: AsyncSession, vessel: Vessel, start: datetime, end: datetime, mmsis: Sequence[int] = ()
) -> Optional[float]:
    """Draft reported after the encounter minus draft reported before it.

    ``mmsis`` lists every MMSI of the ship when it used more than one.
    """
    lead = timedelta(hours=settings.STS_DRAFT_LOOKBACK_HOURS)
    lag = timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    edge = timedelta(hours=1)
    rows = (
        await session.execute(
            select(VesselPosition.time, VesselPosition.draft)
            .where(
                VesselPosition.mmsi.in_(mmsis or (vessel.mmsi,)),
                VesselPosition.time.between(start - lead, end + lag),
                VesselPosition.draft.isnot(None),
            )
            .order_by(VesselPosition.time.asc())
        )
    ).all()
    before = valid_drafts([r for r in rows if r.time <= start + edge], vessel.length)
    after = valid_drafts([r for r in rows if r.time >= end - edge], vessel.length)
    if not before or not after:
        return None
    return round(after[-1] - before[-1], 2)


def _describe_basis(
    vessels: Sequence[Vessel], changes: Sequence[ShipChange], cargo: CargoAssessment
) -> tuple[str, Optional[int]]:
    """Whether the amount belongs to this meeting alone, and else which ship's draft covers more."""
    sharing = sorted(
        (change.share is not None, vessel.mmsi) for vessel, change in zip(vessels, changes) if change.others
    )
    if not sharing or cargo.from_mmsi is None:
        return "own", None
    return ("shared" if cargo.barrels is None else "split"), sharing[0][1]


async def assess_event(
    session: AsyncSession, event: STSEvent, vessel_a: Vessel, vessel_b: Vessel, book: Optional[MeetingBook] = None
) -> set[UUID]:
    """Fill the draft changes and oil-transfer estimate on ``event``, the first row of its meeting.

    Without ``book`` the ships' other meetings are not known, so the event stays marked for another
    look. Returns the other events that share a draft change with it.
    """
    rows = (await load_recordings(session, [event.meeting_id])).get(event.meeting_id) if event.meeting_id else None
    rows = rows or [event]
    end = meeting_end(rows) or datetime.now(timezone.utc)
    known = book or MeetingBook((), ShipLinks({}))
    changes = []
    for vessel, partner, stored in (
        (vessel_a, vessel_b, event.vessel_a_draft_change),
        (vessel_b, vessel_a, event.vessel_b_draft_change),
    ):
        met = Meeting(event.id, partner.mmsi, rows[0].start_time, end)
        change = await ship_change(session, known, vessel, met)
        alone = len(known.around(vessel.mmsi, met)) == 1
        # Keep what the live scan measured when the stored positions say nothing.
        changes.append(change._replace(metres=stored) if change.metres is None and alone else change)
    metres = [change.metres for change in changes]
    shares = [change.share for change in changes]
    cargo = assess_cargo(vessel_a, vessel_b, *metres, shares)
    event.vessel_a_draft_change, event.vessel_b_draft_change = (
        change.metres if change.share in (None, 1.0) else round(change.metres * change.share, 2) for change in changes
    )
    event.cargo_transfer = cargo.transfer
    event.cargo_from_mmsi = cargo.from_mmsi
    event.estimated_volume_barrels = cargo.barrels
    event.draft_basis, event.draft_shared_mmsi = _describe_basis((vessel_a, vessel_b), changes, cargo) if book else (None, None)
    return {met.event_id for change in changes for met in change.others}


async def _assess_again(session: AsyncSession, events: Sequence[STSEvent], book: MeetingBook) -> None:
    """Assess ``events``, then those that share a draft change with them, once each."""
    waiting, done = {event.id: event for event in events}, set()
    while waiting:
        event_id, event = waiting.popitem()
        done.add(event_id)
        vessels = [await session.get(Vessel, mmsi) for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi)]
        if None in vessels:
            # Otherwise it would be tried again in every scan
            event.cargo_transfer, event.draft_basis = event.cargo_transfer or "unknown", "own"
            continue
        for other_id in await assess_event(session, event, *vessels, book) - done - waiting.keys():
            if other := await session.get(STSEvent, other_id):
                waiting[other_id] = other


async def _recent_unconfirmed(session: AsyncSession) -> list[STSEvent]:
    """Crews often update draft after leaving, so meetings that ended recently are checked again."""
    since = datetime.now(timezone.utc) - timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    recording = aliased(STSEvent)
    ended_recently = select(func.coalesce(recording.meeting_id, recording.id)).where(recording.end_time >= since)
    query = select(STSEvent).where(
        STSEvent.id.in_(ended_recently),
        STSEvent.status != "dismissed",
        or_(STSEvent.cargo_transfer.is_(None), STSEvent.cargo_transfer != "confirmed"),
    )
    return list((await session.execute(query)).scalars().all())


async def _never_compared(session: AsyncSession, limit: int) -> list[STSEvent]:
    """Ended events not yet compared with the ships' other meetings; those with an amount come first."""
    query = (
        select(STSEvent)
        .where(
            STSEvent.end_time.isnot(None),
            STSEvent.status != "dismissed",
            STSEvent.draft_basis.is_(None),
            or_(STSEvent.meeting_id.is_(None), STSEvent.meeting_id == STSEvent.id),
        )
        .order_by(STSEvent.estimated_volume_barrels.is_(None), STSEvent.end_time.desc())
        .limit(limit)
    )
    return list((await session.execute(query)).scalars().all())


def _confirm(event: STSEvent) -> None:
    event.confidence = round(min((event.confidence or 0.0) + settings.STS_DRAFT_CONFIDENCE, 1.0), 2)
    if event.confidence > 0.6:
        event.status = "confirmed"


async def refresh_evidence(session: AsyncSession, backfill: int = 25) -> int:
    """After a scan: join repeat meetings, then assess what is new. Returns the newly confirmed transfers.

    Old events only get their evidence: status and confidence feed the daily counts, so they stay.
    """
    await join_repeat_meetings(session)
    if not await drafts_are_repaired(session):
        return 0  # An event is assessed once, so not from wrong drafts. The next scans catch up
    recent = await _recent_unconfirmed(session)
    events = {event.id: event for event in (*recent, *await _never_compared(session, backfill))}
    if not events:
        return 0
    already_counted = {
        event.id for event in recent if (event.vessel_a_draft_change or 0) * (event.vessel_b_draft_change or 0) < 0
    }
    book = await load_meeting_book(session, min(event.start_time for event in events.values()) - _BOOK_LEAD)
    await _assess_again(session, list(events.values()), book)
    confirmed = [event for event in recent if event.cargo_transfer == "confirmed" and event.id not in already_counted]
    for event in confirmed:
        _confirm(event)
    return len(confirmed)
