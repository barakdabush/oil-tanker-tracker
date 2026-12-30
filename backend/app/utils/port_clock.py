"""Since when a ship lies in a port, or still at sea: one rule for the ships now and for past days.

`vessel_state_history` starts a new period at every silence, at every change of port and at every short change of state.
The clock of a ship keeps running through these as long as it lies in the same place.
"""

from datetime import datetime, timedelta
from typing import Callable, Iterator, Optional, Sequence

from app.utils.geo import haversine_km
from app.utils.port_calls import IN_PORT_STATES, LYING_AT_SEA_STATES, MAX_BREAK, SILENT_STATES, StateInterval

CLOCKED_STATES = (*IN_PORT_STATES, *LYING_AT_SEA_STATES)
SAME_PLACE_KM = 1.0
SAME_PLACE_AT_SEA_KM = 20.0  # Without an anchor a ship drifts: this is 48 hours at 0.2 knots
FLOATING_STORAGE_AFTER = timedelta(days=7)
MAX_SILENCE = timedelta(hours=48)
# A ship is called silent this long after its last report
SILENT_AFTER = timedelta(hours=6)


def _clock(state: str) -> str:
    """The two states of lying still at sea have one clock, or a week at sea would start a new week."""
    return "at_sea" if state in LYING_AT_SEA_STATES else state


def _same_place(first: StateInterval, second: StateInterval, reach_km: float) -> bool:
    places = (first.latitude, first.longitude, second.latitude, second.longitude)
    return None not in places and haversine_km(*places) <= reach_km


def _went_away(period: StateInterval, length: timedelta) -> bool:
    """Whether it sailed, or lay in the other part of a port, for so long that it was no error."""
    return length >= MAX_BREAK and (period.state in IN_PORT_STATES or period.state.startswith("in_transit"))


def lying_since(periods: Sequence[StateInterval]) -> datetime:
    """When the clock of the last period started. ``periods``: all of one ship, oldest first, each with where it began.

    Waiting, lying at berth and lying at sea each have their own clock. The port does not matter.
    """
    stay = back_at = periods[-1]
    reach_km = SAME_PLACE_AT_SEA_KM if stay.state in LYING_AT_SEA_STATES else SAME_PLACE_KM
    since = until = stay.started_at
    silence = timedelta(0)
    for period in reversed(periods[:-1]):
        length = until - period.started_at
        until = period.started_at
        if _clock(period.state) == _clock(stay.state):
            # It may have shifted during that stay, so from here on its place is where that stay began
            since, back_at, silence = period.started_at, period, timedelta(0)
            continue
        silence = silence + length if period.state in SILENT_STATES else timedelta(0)
        if not _same_place(period, back_at, reach_km) or silence + SILENT_AFTER > MAX_SILENCE or _went_away(period, length):
            break
    return since


def floating_storage_times(
    periods: Sequence[StateInterval],
    heard_until: datetime,
    is_storage_place: Callable[[Optional[float], Optional[float]], bool],
) -> Iterator[tuple[datetime, datetime]]:
    """The times at which the ship was floating storage: loaded, and still at sea for a week. ``periods``: oldest first.

    A period without an end goes on until the ship was heard last, as nobody ends it when we stop looking at a ship.
    """
    for i, period in enumerate(periods):
        if period.state not in LYING_AT_SEA_STATES or period.cargo_status != "laden":
            continue
        if not is_storage_place(period.latitude, period.longitude):
            continue
        start = max(period.started_at, lying_since(periods[: i + 1]) + FLOATING_STORAGE_AFTER)
        end = period.ended_at or heard_until
        if start < end:
            yield start, end
