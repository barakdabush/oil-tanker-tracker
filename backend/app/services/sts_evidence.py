"""Database evidence for an STS encounter: headings, drafts and sanctions."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import OfacSanctionedVessel, STSEvent, Vessel, VesselPosition
from app.services.ais_tracks import load_track
from app.types.hull import ShipId
from app.utils.journey import PAIR_SEARCH, drafts_around, full_meeting, valid_drafts
from app.utils.sts_cargo import assess_cargo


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


def _on_ofac_list(vessels: Sequence[Vessel | ShipId]):
    """Condition matching any of the vessels by IMO or MMSI."""
    conditions = [OfacSanctionedVessel.mmsi.in_([v.mmsi for v in vessels])]
    imos = [v.imo for v in vessels if v.imo]
    if imos:
        conditions.append(OfacSanctionedVessel.imo.in_(imos))
    return or_(*conditions)


async def any_sanctioned(session: AsyncSession, vessels: Sequence[Vessel | ShipId]) -> bool:
    """True when any of them is on the OFAC list."""
    found = await session.execute(select(OfacSanctionedVessel.uid).where(_on_ofac_list(vessels)).limit(1))
    return found.first() is not None


async def sanction_program(session: AsyncSession, ship: Sequence[ShipId]) -> Optional[str]:
    """The OFAC program a tanker is listed under by any of its numbers, or None."""
    found = await session.execute(select(OfacSanctionedVessel.program).where(_on_ofac_list(ship)).limit(1))
    row = found.first()
    return (row.program or "SDN") if row else None


async def meeting_draft_changes(session: AsyncSession, vessels: Sequence[Vessel], start: datetime, end: datetime) -> list[Optional[float]]:
    """Each ship's draft change over the whole meeting, which can be longer than the recorded part."""
    since = start - PAIR_SEARCH - timedelta(hours=settings.STS_DRAFT_LOOKBACK_HOURS)
    until = end + PAIR_SEARCH + timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    tracks = [await load_track(session, (vessel.mmsi,), since, until) for vessel in vessels]
    window = full_meeting(start, end, tracks, vessels)
    drafts = [drafts_around(track, vessel.length, *window) for track, vessel in zip(tracks, vessels)]
    return [None if None in pair else round(pair[1] - pair[0], 2) for pair in drafts]


async def assess_event(session: AsyncSession, event: STSEvent, vessel_a: Vessel, vessel_b: Vessel) -> None:
    """Fill the draft changes and oil-transfer estimate on ``event``."""
    end = event.end_time or datetime.now(timezone.utc)
    change_a, change_b = await meeting_draft_changes(session, (vessel_a, vessel_b), event.start_time, end)
    # Keep what the live scan measured when the stored positions say nothing.
    change_a = event.vessel_a_draft_change if change_a is None else change_a
    change_b = event.vessel_b_draft_change if change_b is None else change_b
    cargo = assess_cargo(vessel_a, vessel_b, change_a, change_b)
    event.vessel_a_draft_change = change_a
    event.vessel_b_draft_change = change_b
    event.cargo_transfer = cargo.transfer
    event.cargo_from_mmsi = cargo.from_mmsi
    event.estimated_volume_barrels = cargo.barrels


async def reassess_recent_events(session: AsyncSession) -> int:
    """Crews often update draft after leaving, so re-check events that ended recently.

    Returns how many became confirmed transfers.
    """
    since = datetime.now(timezone.utc) - timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    events = (
        await session.execute(
            select(STSEvent).where(
                STSEvent.end_time >= since,
                STSEvent.status != "dismissed",
                or_(STSEvent.cargo_transfer.is_(None), STSEvent.cargo_transfer != "confirmed"),
            )
        )
    ).scalars().all()
    newly_confirmed = 0
    for event in events:
        vessel_a = await session.get(Vessel, event.vessel_a_mmsi)
        vessel_b = await session.get(Vessel, event.vessel_b_mmsi)
        if vessel_a is None or vessel_b is None:
            continue
        already_counted = (event.vessel_a_draft_change or 0) * (event.vessel_b_draft_change or 0) < 0
        await assess_event(session, event, vessel_a, vessel_b)
        if event.cargo_transfer == "confirmed" and not already_counted:
            event.confidence = round(min((event.confidence or 0.0) + settings.STS_DRAFT_CONFIDENCE, 1.0), 2)
            if event.confidence > 0.6:
                event.status = "confirmed"
            newly_confirmed += 1
    return newly_confirmed


async def backfill_draft_evidence(session: AsyncSession, limit: int = 25) -> int:
    """Assess ended events saved before draft evidence existed, a few per scan.

    Only the evidence is filled: status and confidence feed the daily counts, so they stay.
    """
    settled = datetime.now(timezone.utc) - timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
    events = (
        await session.execute(
            select(STSEvent)
            .where(STSEvent.end_time < settled, STSEvent.status != "dismissed", STSEvent.cargo_transfer.is_(None))
            .order_by(STSEvent.end_time.desc())
            .limit(limit)
        )
    ).scalars().all()
    for event in events:
        vessels = [await session.get(Vessel, mmsi) for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi)]
        if None in vessels:
            event.cargo_transfer = "unknown"  # Otherwise it would be tried again in every scan
        else:
            await assess_event(session, event, *vessels)
    return len(events)
