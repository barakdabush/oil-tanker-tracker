"""Port calls from the vessel state classifier's interval log.

`VesselStateClassifier` writes one `vessel_state_history` interval per state change,
matching ships to ports by berth / anchorage polygons where a port has them and by
distance otherwise. A port call is a run of in-port intervals (berthed or waiting at
anchor) at one port that includes at least one berthed interval. Short breaks, such as
shifting between berths or a brief AIS gap, do not end a call. Nor does a longer silence
at the berth: many berths are not heard by any receiver.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional

from app.utils.geo import haversine_km

IN_PORT_STATES = ("at_port", "anchored_waiting")
# Lying still away from ports: the second is the first after a week, with cargo
LYING_AT_SEA_STATES = ("idle_drifting", "floating_storage")
BERTHED_STATE = "at_port"
# A finished wait at least this long counts the call as one that waited at anchor.
WAITED_MIN_HOURS = 1.0
# Before a stay that starts after one of these, the ship's arrival time is unknown.
SILENT_STATES = ("dark", "out_of_range")
# A break shorter than this between two stays at the same port is one call.
MAX_BREAK = timedelta(hours=3)
# A ship last heard this close to where she is heard again did not leave in between
SAME_SPOT_KM = 2.0
# Silent longer than this may be a whole voyage to a meeting at sea and back
MAX_SILENT_STAY = timedelta(days=4)
# Wait this long after departure before judging the call: crews often update the
# AIS draft only after sailing.
DEPARTURE_SETTLE = timedelta(hours=6)

# Many crews report the new draft days after sailing. Later than this it may belong to something else.
LATE_DRAFT = timedelta(days=5)
# A late change must be a real cargo, as crews also change the ballast at sea
LATE_MIN_CHANGE_M = 1.0
LATE_MIN_SHARE_OF_CAPACITY = 0.25

# Call outcomes
LOADING = "loading"
UNLOADING = "unloading"
NO_CHANGE = "no_change"  # both drafts known, change under the threshold
NO_DRAFT = "no_draft"    # draft unknown before or after the call


@dataclass(frozen=True)
class StateInterval:
    state: str
    port_id: Optional[int]
    started_at: datetime
    ended_at: Optional[datetime]  # None while the state is still current
    latitude: Optional[float] = None  # Where the ship was at the start
    longitude: Optional[float] = None
    cargo_status: Optional[str] = None  # At the start


@dataclass(frozen=True)
class PortCall:
    port_id: int
    arrival_time: datetime
    berth_start: datetime
    departure_time: datetime


@dataclass(frozen=True)
class Berthing:
    """The first berth of a port call, and the wait from arrival in the port area to it."""

    port_id: int
    arrival_time: datetime
    berth_start: datetime
    # False when the stay starts right after an AIS silence or at the start of the
    # history read: the ship may have arrived earlier, so the wait is a lower bound.
    arrival_known: bool

    @property
    def wait_hours(self) -> float:
        return max(0.0, (self.berth_start - self.arrival_time).total_seconds() / 3600.0)


def _is_in_port(iv: StateInterval) -> bool:
    return iv.state in IN_PORT_STATES and iv.port_id is not None


def _silent_at(spot: StateInterval, gap: list[StateInterval]) -> bool:
    """Whether the ship fell silent during ``gap`` and was not heard away from ``spot`` in it.

    A state that was heard elsewhere means a trip, as of a lightering shuttle, and so a new call.
    """
    if spot.latitude is None or spot.longitude is None or not any(iv.state in SILENT_STATES for iv in gap):
        return False
    return all(
        iv.latitude is not None and iv.longitude is not None
        and haversine_km(iv.latitude, iv.longitude, spot.latitude, spot.longitude) <= SAME_SPOT_KM
        for iv in gap
    )


def _fell_silent(gap: list[StateInterval]) -> StateInterval:
    """The first silence of a gap: it starts where the ship was last heard, which is where she lies."""
    return next(iv for iv in gap if iv.state in SILENT_STATES)


def _back_after_silence(left: StateInterval, back: StateInterval, gap: list[StateInterval]) -> bool:
    """Whether ``back`` is the same stay as ``left``: the ship only fell silent in between."""
    return (
        back.port_id == left.port_id
        and back.started_at - left.ended_at <= MAX_SILENT_STAY
        and _silent_at(back, gap)
    )


def find_berthings(intervals: Iterable[StateInterval]) -> list[Berthing]:
    """One berthing per port call of one vessel, oldest first, once the ship reaches a berth.

    Stays are grouped into calls as in `group_port_calls`: a break shorter than
    `MAX_BREAK` before returning to the same port does not end the call. Unlike a call,
    a berthing does not wait for the departure: the wait is final once the berth starts.
    Later berth shifts in the same call do not make a second berthing.
    """
    ordered = sorted(intervals, key=lambda iv: iv.started_at)
    berthings: list[Berthing] = []
    port_id: Optional[int] = None
    arrival: Optional[datetime] = None
    arrival_known = False
    berthed = False
    last_stay = 0
    last_stay_end: Optional[datetime] = None

    for i, iv in enumerate(ordered):
        if not _is_in_port(iv):
            continue
        same_call = last_stay_end is not None and port_id == iv.port_id and (
            iv.started_at - last_stay_end < MAX_BREAK
            or _back_after_silence(ordered[last_stay], iv, ordered[last_stay + 1 : i])
        )
        if not same_call:
            previous = ordered[i - 1] if i > 0 else None
            port_id, arrival, berthed = iv.port_id, iv.started_at, False
            arrival_known = previous is not None and previous.state not in SILENT_STATES
        if iv.state == BERTHED_STATE and not berthed:
            berthings.append(Berthing(port_id, arrival, iv.started_at, arrival_known))
            berthed = True
        last_stay, last_stay_end = i, iv.ended_at
        if last_stay_end is None:
            break  # still in port: nothing can follow
    return berthings


def group_port_calls(intervals: Iterable[StateInterval], now: datetime) -> list[PortCall]:
    """Completed port calls of one vessel, oldest first.

    After each stay at a port, the intervals up to the next stay anywhere are a break:
    - back at the same port after less than `MAX_BREAK`: still the same call;
    - silent where she lay, and heard there again within `MAX_SILENT_STAY`: still the same call;
      while such a silence lasts it is undecided;
    - at another port, or away for `MAX_BREAK` or more: the vessel left, call complete;
    - nothing after the stay yet, or a short break still going: undecided, stop.
    A completed call is kept if it had a berthed interval and the departure is at
    least `DEPARTURE_SETTLE` old.
    """
    ordered = sorted(intervals, key=lambda iv: iv.started_at)
    calls: list[PortCall] = []
    run: list[StateInterval] = []

    i = 0
    while i < len(ordered):
        iv = ordered[i]
        if not _is_in_port(iv):
            i += 1
            continue
        run.append(iv)
        if iv.ended_at is None:
            break  # still in port

        j = i + 1
        break_time = timedelta(0)
        while j < len(ordered) and not _is_in_port(ordered[j]):
            break_time += (ordered[j].ended_at or now) - ordered[j].started_at
            j += 1
        next_stay = ordered[j] if j < len(ordered) else None

        gap = ordered[i + 1 : j]
        if next_stay is not None and next_stay.port_id == iv.port_id and (
            break_time < MAX_BREAK or _back_after_silence(iv, next_stay, gap)
        ):
            i = j
            continue
        if next_stay is None and (
            break_time < MAX_BREAK
            or (gap[-1].state in SILENT_STATES and now - iv.ended_at < MAX_SILENT_STAY and _silent_at(_fell_silent(gap), gap))
        ):
            break  # cannot tell yet whether it left

        berthed = [r for r in run if r.state == BERTHED_STATE]
        if berthed and iv.ended_at <= now - DEPARTURE_SETTLE:
            calls.append(
                PortCall(
                    port_id=iv.port_id,
                    arrival_time=run[0].started_at,
                    berth_start=berthed[0].started_at,
                    departure_time=iv.ended_at,
                )
            )
        run = []
        i = j
    return calls




def classify_call_cargo(
    draft_in: Optional[float],
    draft_out: Optional[float],
    threshold_m: float,
) -> str:
    """Loading, unloading, no_change or no_draft from the drafts before and after the call."""
    if draft_in is None or draft_out is None:
        return NO_DRAFT
    change = draft_out - draft_in
    if change > threshold_m:
        return LOADING
    if change < -threshold_m:
        return UNLOADING
    return NO_CHANGE


@dataclass(frozen=True)
class CallDrafts:
    """The drafts a ship reported around one port call. None or empty: she reported none."""

    before: Optional[float]  # last one before the call
    after: Optional[float]  # last one up to 12 hours after departure
    at_berth: Optional[float]  # last one during the stay, for a ship that then fell silent
    late: tuple[float, ...]  # the ones after that, oldest first, until her next stop or ship-to-ship meeting


def pick_departure_draft(drafts: CallDrafts, threshold_m: float, is_cargo: Callable[[float, float], bool]) -> Optional[float]:
    """The draft the ship left with. ``is_cargo(before, after)``: whether a late change is large enough to be cargo."""
    if drafts.before is None:
        return drafts.after
    if drafts.after is not None and abs(drafts.after - drafts.before) > threshold_m:
        return drafts.after
    unsure = drafts.late if drafts.after is not None else (drafts.at_berth, *drafts.late)
    return next((draft for draft in unsure if draft is not None and is_cargo(drafts.before, draft)), drafts.after)
