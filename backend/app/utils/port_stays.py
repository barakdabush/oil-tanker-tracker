"""How long a ship lies in a port when we do not hear it all the time.

`vessel_state_history` says what we heard, so a silence ends a stay there and the next report starts a new one. Here two
stays at one port are one when the ship is heard again at the same place within 48 hours. When that is not so, its arrival
is unknown: it lies there at least since we heard it.
"""

from datetime import datetime, timedelta
from typing import Optional, Sequence

from app.types.port_stays import HeardInterval, Lying, Stay
from app.utils.geo import haversine_km
from app.utils.port_calls import BERTHED_STATE, IN_PORT_STATES, MAX_BREAK, SILENT_STATES

MAX_SILENCE = timedelta(hours=48)
SAME_PLACE_KM = 1.0
# A ship is called silent this long after its last report (DARK_AGE_HOURS of the state classifier)
SILENT_AFTER = timedelta(hours=6)


def _in_port(interval: HeardInterval) -> bool:
    return interval.state in IN_PORT_STATES and interval.port_id is not None


def _is_silent(interval: HeardInterval) -> bool:
    return interval.state in SILENT_STATES


def _lay_there_silently(before: HeardInterval, between: Sequence[HeardInterval], after: HeardInterval) -> bool:
    """Whether the ship did not leave the port in the silence ``between`` two stays."""
    silences = [interval for interval in between if _is_silent(interval)]
    if not silences or before.port_id != after.port_id:
        return False
    places = (silences[0].latitude, silences[0].longitude, after.latitude, after.longitude)
    if None in places or haversine_km(*places) > SAME_PLACE_KM:
        return False
    heard = sum((i.ended_at - i.started_at for i in between if not _is_silent(i)), timedelta(0))
    return heard < MAX_BREAK and silences[-1].ended_at - silences[0].started_at + SILENT_AFTER <= MAX_SILENCE


def find_lying(intervals: Sequence[HeardInterval], first: Optional[Lying] = None) -> list[Optional[Lying]]:
    """For every interval of one ship (oldest first): where it lies and since when. None: not in a port, or unknown.

    ``first``: the stored result of the first interval, when older ones were not loaded.
    """
    found: list[Optional[Lying]] = [None] * len(intervals)
    last: Optional[int] = None  # The stay before this one
    for n, interval in enumerate(intervals):
        if not _in_port(interval):
            continue
        heard_arriving = n > 0 and not _is_silent(intervals[n - 1])
        found[n] = Lying(interval.port_id, interval.state, interval.started_at, heard_arriving)
        if n == 0 and first is not None:
            found[n] = first
        if last is not None and _lay_there_silently(intervals[last], intervals[last + 1 : n], interval):
            for m in range(last + 1, n):
                if _is_silent(intervals[m]):
                    found[m] = found[last]
            if intervals[last].state == interval.state:
                found[n] = found[last]
        last = n
    return found


def find_stays(intervals: Sequence[HeardInterval], now: datetime) -> list[Stay]:
    """The visits of one ship with a berth, oldest first.

    As in `group_port_calls`, a break under 3 hours does not end a visit. Nor does a silence in which the ship lay still.
    """
    visits: list[list[int]] = []
    for n, interval in enumerate(intervals):
        if not _in_port(interval):
            continue
        if visits:
            last = visits[-1][-1]
            before, between = intervals[last], intervals[last + 1 : n]
            short_break = before.port_id == interval.port_id and interval.started_at - before.ended_at < MAX_BREAK
            if short_break or _lay_there_silently(before, between, interval):
                visits[-1].append(n)
                continue
        visits.append([n])
    return [stay for visit in visits if (stay := _describe(visit, intervals, now)) is not None]


def _describe(visit: list[int], intervals: Sequence[HeardInterval], now: datetime) -> Optional[Stay]:
    berth = next((n for n in visit if intervals[n].state == BERTHED_STATE), None)
    if berth is None:
        return None
    first, last = visit[0], visit[-1]

    def heard_starting(n: int) -> bool:
        return n > 0 and not _is_silent(intervals[n - 1])

    departure, departure_known = intervals[last].ended_at, False
    if departure is not None:
        after = intervals[last + 1 :]
        departure_known = bool(after) and not _is_silent(after[0])
        came_back = any(_in_port(interval) for interval in after)
        # Until then it can still turn out that the ship did not leave
        wait_for = MAX_BREAK if departure_known else MAX_SILENCE - SILENT_AFTER
        heard_elsewhere = any(not _is_silent(i) and (i.ended_at or now) - i.started_at >= MAX_BREAK for i in after)
        if not came_back and not heard_elsewhere and now - departure < wait_for:
            departure, departure_known = None, False
    return Stay(
        intervals[first].port_id, intervals[first].started_at, heard_starting(first), intervals[berth].started_at,
        heard_starting(first) and heard_starting(berth), departure, departure_known,
    )
