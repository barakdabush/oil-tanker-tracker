"""Port calls from the vessel state classifier's interval log.

`VesselStateClassifier` writes one `vessel_state_history` interval per state change,
matching ships to ports by berth / anchorage polygons where a port has them and by
distance otherwise. A port call is a run of in-port intervals (berthed or waiting at
anchor) at one port that includes at least one berthed interval. Short breaks, such as
shifting between berths or a brief AIS gap, do not end a call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Optional

IN_PORT_STATES = ("at_port", "anchored_waiting")
BERTHED_STATE = "at_port"
# A break shorter than this between two stays at the same port is one call.
MAX_BREAK = timedelta(hours=3)
# Wait this long after departure before judging the call: crews often update the
# AIS draft only after sailing.
DEPARTURE_SETTLE = timedelta(hours=6)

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


@dataclass(frozen=True)
class PortCall:
    port_id: int
    arrival_time: datetime
    berth_start: datetime
    departure_time: datetime


def _is_in_port(iv: StateInterval) -> bool:
    return iv.state in IN_PORT_STATES and iv.port_id is not None


def group_port_calls(intervals: Iterable[StateInterval], now: datetime) -> list[PortCall]:
    """Completed port calls of one vessel, oldest first.

    After each stay at a port, the intervals up to the next stay anywhere are a break:
    - back at the same port after less than `MAX_BREAK`: still the same call;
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

        if next_stay is not None and next_stay.port_id == iv.port_id and break_time < MAX_BREAK:
            i = j
            continue
        if next_stay is None and break_time < MAX_BREAK:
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
