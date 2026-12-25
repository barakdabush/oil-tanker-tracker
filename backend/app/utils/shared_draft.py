"""Which draft update belongs to which of a ship's meetings. Pure functions over recorded tracks."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple, Optional
from uuid import UUID

from app.config import settings
from app.utils.journey import DRAFT_EDGE, between, drafts_around, until_next_stop, valid_drafts


class Meeting(NamedTuple):
    event_id: UUID
    partner: int
    start: datetime
    end: datetime
    partner_change: Optional[float] = None  # stored draft change of the partner


class DraftUpdate(NamedTuple):
    metres: Optional[float]
    meetings: tuple[Meeting, ...]  # those since the last time the draft changed


def is_change(metres: Optional[float]) -> bool:
    return metres is not None and abs(metres) >= settings.STS_MIN_DRAFT_CHANGE_M


def _between_meetings(track: Sequence, length: Optional[float], end: datetime, start: datetime) -> tuple[Optional[float], bool]:
    """Last draft reported between two meetings, and whether the ship stopped elsewhere in between."""
    if start <= end:
        return None, False
    fixes = between(track, end - DRAFT_EDGE, start + DRAFT_EDGE)
    here = until_next_stop(fixes)
    drafts = valid_drafts(here, length)
    return (drafts[-1] if drafts else None), len(here) < len(fixes)


def attribute_change(
    track: Sequence, length: Optional[float], meetings: Sequence[Meeting], event_id: UUID
) -> Optional[DraftUpdate]:
    """The draft update that covers the meeting ``event_id``; ``meetings`` are oldest first.

    Every update covers all the meetings since the one before. A stop elsewhere starts afresh,
    because oil may have been handled there.
    """
    level = drafts_around(track, length, meetings[0].start, meetings[0].end)[0]
    waiting: list[Meeting] = []
    for index, meeting in enumerate(meetings):
        waiting.append(meeting)
        last = index == len(meetings) - 1
        if last:
            after, moved_on = drafts_around(track, length, meeting.start, meeting.end)[1], True
        else:
            after, moved_on = _between_meetings(track, length, meeting.end, meetings[index + 1].start)
        change = None if None in (level, after) else round(after - level, 2)
        if is_change(change) or moved_on:
            if any(met.event_id == event_id for met in waiting):
                return DraftUpdate(change, tuple(waiting))
            waiting = []
            level = after if after is not None else level
        elif level is None:
            level, waiting = after, waiting if after is None else []
        if moved_on and not last:
            level = drafts_around(track, length, meetings[index + 1].start, meetings[index + 1].end)[0]
    return None
