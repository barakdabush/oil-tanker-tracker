"""Since when a ship lies in a port: one rule for the ships now and for past days.

`vessel_state_history` starts a new period at every silence, at every change of port and at every short change of state.
The clock of a ship keeps running through these as long as it lies in the same place.
"""

from datetime import datetime, timedelta
from typing import Sequence

from app.utils.geo import haversine_km
from app.utils.port_calls import IN_PORT_STATES, MAX_BREAK, SILENT_STATES, StateInterval

SAME_PLACE_KM = 1.0
MAX_SILENCE = timedelta(hours=48)
# A ship is called silent this long after its last report
SILENT_AFTER = timedelta(hours=6)


def _same_place(first: StateInterval, second: StateInterval) -> bool:
    places = (first.latitude, first.longitude, second.latitude, second.longitude)
    return None not in places and haversine_km(*places) <= SAME_PLACE_KM


def _went_away(period: StateInterval, length: timedelta) -> bool:
    """Whether it sailed, or lay in the other part of a port, for so long that it was no error."""
    return length >= MAX_BREAK and (period.state in IN_PORT_STATES or period.state.startswith("in_transit"))


def lying_since(periods: Sequence[StateInterval]) -> datetime:
    """When the clock of the last period started. ``periods``: all of one ship, oldest first, each with where it began.

    Waiting and lying at berth each have their own clock. The port does not matter.
    """
    stay = back_at = periods[-1]
    since = until = stay.started_at
    silence = timedelta(0)
    for period in reversed(periods[:-1]):
        length = until - period.started_at
        until = period.started_at
        if period.state == stay.state:
            # It may have shifted during that stay, so from here on its place is where that stay began
            since, back_at, silence = period.started_at, period, timedelta(0)
            continue
        silence = silence + length if period.state in SILENT_STATES else timedelta(0)
        if not _same_place(period, back_at) or silence + SILENT_AFTER > MAX_SILENCE or _went_away(period, length):
            break
    return since
