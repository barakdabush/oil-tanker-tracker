"""How far apart two ships were over time, from tracks reported at different moments."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from datetime import datetime, timedelta

from app.utils.geo import haversine_km

_KM_PER_NM = 1.852
_SAMPLES = 160  # Enough for a smooth line on a phone or a laptop
_SILENCE = timedelta(hours=6)  # Across a longer gap the position in between is a guess


def _position(track: Sequence, times: list[datetime], when: datetime) -> tuple[float, float, bool]:
    """Position on the straight line between the two nearest reports, and whether it is a guess."""
    after = min(max(bisect_right(times, when), 1), len(track) - 1)
    a, b = track[after - 1], track[after]
    span = b.time - a.time
    share = (when - a.time) / span if span else 0.0
    lon_step = (b.longitude - a.longitude + 180) % 360 - 180  # The short way round the date line
    lat = a.latitude + (b.latitude - a.latitude) * share
    return lat, a.longitude + lon_step * share, span > _SILENCE


def separation_series(track_a: Sequence, track_b: Sequence, edges: Sequence[datetime] = ()) -> list[dict]:
    """Evenly spaced distances for the time both ships were tracked, plus one at each edge."""
    if len(track_a) < 2 or len(track_b) < 2:
        return []
    start = max(track_a[0].time, track_b[0].time)
    end = min(track_a[-1].time, track_b[-1].time)
    if start >= end:
        return []
    moments = {start + (end - start) * (i / (_SAMPLES - 1)) for i in range(_SAMPLES)}
    moments.update(edge for edge in edges if start < edge < end)
    times_a, times_b = [f.time for f in track_a], [f.time for f in track_b]
    series = []
    for when in sorted(moments):
        lat_a, lon_a, guess_a = _position(track_a, times_a, when)
        lat_b, lon_b, guess_b = _position(track_b, times_b, when)
        distance = haversine_km(lat_a, lon_a, lat_b, lon_b) / _KM_PER_NM
        series.append({"time": when, "distance_nm": round(distance, 1), "estimated": guess_a or guess_b})
    return series
