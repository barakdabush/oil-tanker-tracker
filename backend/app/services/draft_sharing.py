"""How much of a ship's draft change belongs to one STS meeting.

Crews often update the draft only after several transfers. When a ship met others before it
reported a new draft, that one change covers all of those meetings. It is divided by what each
partner's own draft says. When a partner's draft says nothing, the parts are unknown.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Vessel
from app.services.ais_tracks import load_track
from app.services.sts_event_filter import load_valid_sts_events
from app.services.sts_meetings import ShipLinks, load_ship_links
from app.utils.cargo import estimate_cargo_volume
from app.utils.journey import PAIR_SEARCH, full_meeting
from app.utils.shared_draft import DraftUpdate, Meeting, attribute_change, is_change

_LINK = timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)
_LEAD = PAIR_SEARCH + timedelta(hours=settings.STS_DRAFT_LOOKBACK_HOURS)
_LAG = PAIR_SEARCH + timedelta(hours=settings.STS_DRAFT_FOLLOWUP_HOURS)


class ShipChange(NamedTuple):
    metres: Optional[float]  # for all the meetings it covers
    share: Optional[float] = 1.0  # the part of this meeting; None when unknown
    others: tuple[Meeting, ...] = ()  # the other meetings it covers


class MeetingBook:
    """Every real meeting of every ship, for finding what else a ship did around one meeting."""

    def __init__(self, events: Sequence, links: ShipLinks):
        self.links = links
        self._by_ship: dict[int, list[Meeting]] = defaultdict(list)
        for event in events:
            if event.status != "dismissed" and event.end_time is not None:
                for own, partner, partner_change in (
                    (event.vessel_a_mmsi, event.vessel_b_mmsi, event.vessel_b_draft_change),
                    (event.vessel_b_mmsi, event.vessel_a_mmsi, event.vessel_a_draft_change),
                ):
                    meeting = Meeting(event.id, partner, event.start_time, event.end_time, partner_change)
                    self._by_ship[links.ship(own)].append(meeting)

    def around(self, mmsi: int, meeting: Meeting) -> list[Meeting]:
        """``meeting`` and those of the same ship linked to it by short breaks, oldest first."""
        others = [m for m in self._by_ship.get(self.links.ship(mmsi), ()) if m.event_id != meeting.event_id]
        chain = [meeting]
        start, end = meeting.start, meeting.end
        while linked := [m for m in others if m.start <= end + _LINK and m.end >= start - _LINK]:
            chain += linked
            others = [m for m in others if m not in linked]
            start, end = min(m.start for m in chain), max(m.end for m in chain)
        return sorted(chain, key=lambda m: (m.start, m.end))


async def load_meeting_book(session: AsyncSession, since: datetime) -> MeetingBook:
    events = await load_valid_sts_events(session, start=since)
    return MeetingBook(events, await load_ship_links(session))


def _is_supply_craft(vessel: Vessel, meeting: Meeting) -> bool:
    """A barge that refuels a tanker hardly moves its draft, unless its own draft says otherwise."""
    small = vessel.dwt is not None and vessel.dwt <= settings.STS_SUPPLY_CRAFT_MAX_DWT
    return small and not is_change(meeting.partner_change)


async def _track(session: AsyncSession, book: MeetingBook, mmsi: int, chain: Sequence[Meeting]) -> list:
    since, until = chain[0].start - _LEAD, max(m.end for m in chain) + _LAG
    return await load_track(session, book.links.mmsis(mmsi), since, until)


async def _attributed(session: AsyncSession, book: MeetingBook, vessel: Vessel, meeting: Meeting) -> Optional[DraftUpdate]:
    """The draft update of ``vessel`` that covers ``meeting``, with every meeting it covers."""
    chain = []
    for met in book.around(vessel.mmsi, meeting):
        partner = await session.get(Vessel, met.partner)
        if met.event_id == meeting.event_id or (partner and not _is_supply_craft(partner, met)):
            chain.append((met, partner))
    meetings = [met for met, _ in chain]
    track = await _track(session, book, vessel.mmsi, meetings)
    windows = []
    for met, partner in chain:
        other = await _track(session, book, partner.mmsi, [met])
        start, end = full_meeting(met.start, met.end, (track, other), (vessel, partner))
        windows.append(met._replace(start=start, end=end))
    return attribute_change(track, vessel.length, windows, meeting.event_id)


async def _partner_estimate(session: AsyncSession, book: MeetingBook, mmsi: int, met: Meeting, change: float) -> Optional[float]:
    """Barrels that the partner's own draft shows for this meeting alone, when it moved the other way."""
    partner = await session.get(Vessel, met.partner)
    seen_by_partner = met._replace(partner=mmsi, partner_change=change)
    update = await _attributed(session, book, partner, seen_by_partner)
    if update is None or len(update.meetings) > 1 or not is_change(update.metres) or update.metres * change > 0:
        return None
    return estimate_cargo_volume(partner.length, partner.beam, update.metres) or None


async def ship_change(session: AsyncSession, book: MeetingBook, vessel: Vessel, meeting: Meeting) -> ShipChange:
    """Draft change of ``vessel`` for ``meeting``, and which part of it belongs to that meeting."""
    update = await _attributed(session, book, vessel, meeting)
    if update is None:
        return ShipChange(None)
    others = tuple(met for met in update.meetings if met.event_id != meeting.event_id)
    if not others or not is_change(update.metres):
        return ShipChange(update.metres)
    estimates = {
        met.event_id: await _partner_estimate(session, book, vessel.mmsi, met, update.metres) for met in update.meetings
    }
    share = None if None in estimates.values() else estimates[meeting.event_id] / sum(estimates.values())
    return ShipChange(update.metres, share, others)
