"""How far apart two ships were over time, from tracks reported at different moments."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.config import settings
from app.utils.geo import haversine_km

_KM_PER_NM = 1.852
_SAMPLES = 160  # Enough for a smooth line on a phone or a laptop
_SILENCE = timedelta(hours=6)  # Across a longer gap the position in between is a guess
_MIN_TAIL = timedelta(hours=1)  # Shorter is only the normal wait for the next report
# Of ships silent for 12-24 h after lying still, 84% were heard again within 2 nm (720 h of tracks,
# December 2026). Of ships that were sailing only 29% were, so their last position says nothing.
_MAX_ASSUMED_STAY = timedelta(hours=24)
_TAIL_SAMPLES = 24


@dataclass(frozen=True)
class Silence:
    """One ship stopped reporting while the other was still tracked."""

    ship: int  # 0 for the first track, 1 for the second
    since: datetime
    assumed_until: Optional[datetime]  # None when it was not known to be at rest, so no position can be assumed


def find_silence(track_a: Sequence, track_b: Sequence) -> Optional[Silence]:
    """Which ship fell silent first, when the other went on reporting after it."""
    if not _shared_time(track_a, track_b):
        return None
    ship = 0 if track_a[-1].time <= track_b[-1].time else 1
    last, other_end = (track_a, track_b)[ship][-1], (track_b, track_a)[ship][-1].time
    if other_end - last.time < _MIN_TAIL:
        return None
    at_rest = last.speed is not None and last.speed < settings.STATIONARY_SPEED_KNOTS
    return Silence(ship, last.time, min(other_end, last.time + _MAX_ASSUMED_STAY) if at_rest else None)


def _shared_time(track_a: Sequence, track_b: Sequence) -> Optional[tuple[datetime, datetime]]:
    if len(track_a) < 2 or len(track_b) < 2:
        return None
    start = max(track_a[0].time, track_b[0].time)
    end = min(track_a[-1].time, track_b[-1].time)
    return (start, end) if start < end else None


def _position(track: Sequence, times: list[datetime], when: datetime) -> tuple[float, float, bool]:
    """Position on the straight line between the two nearest reports, and whether it is a guess.

    After the last report the ship is taken to have stayed where it was.
    """
    if when > times[-1]:
        return track[-1].latitude, track[-1].longitude, True
    after = min(max(bisect_right(times, when), 1), len(track) - 1)
    a, b = track[after - 1], track[after]
    span = b.time - a.time
    share = (when - a.time) / span if span else 0.0
    lon_step = (b.longitude - a.longitude + 180) % 360 - 180  # The short way round the date line
    lat = a.latitude + (b.latitude - a.latitude) * share
    return lat, a.longitude + lon_step * share, span > _SILENCE


def separation_series(track_a: Sequence, track_b: Sequence, edges: Sequence[datetime] = ()) -> list[dict]:
    """Evenly spaced distances for the time both ships were tracked, plus one at each edge.

    When a ship fell silent at rest, estimates from its last position follow for a limited time.
    """
    shared = _shared_time(track_a, track_b)
    if not shared:
        return []
    start, end = shared
    moments = {start + (end - start) * (i / (_SAMPLES - 1)) for i in range(_SAMPLES)}
    silence = find_silence(track_a, track_b)
    last = silence.assumed_until if silence and silence.assumed_until else end
    if last > end:
        moments.update(end + (last - end) * (i / _TAIL_SAMPLES) for i in range(_TAIL_SAMPLES + 1))
    moments.update(edge for edge in edges if start < edge < last)
    times_a, times_b = [f.time for f in track_a], [f.time for f in track_b]
    series = []
    for when in sorted(moments):
        lat_a, lon_a, guess_a = _position(track_a, times_a, when)
        lat_b, lon_b, guess_b = _position(track_b, times_b, when)
        distance = haversine_km(lat_a, lon_a, lat_b, lon_b) / _KM_PER_NM
        series.append({"time": when, "distance_nm": round(distance, 1), "estimated": guess_a or guess_b})
    return series
