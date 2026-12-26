"""The seas behind the lines of which that line is the only way in.

The line itself is stored in ``chokepoints.passage_line``. The border of the sea here starts and ends
at the line, so the two always fit.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

from shapely.geometry import Polygon

from app.types.chokepoints import PassageLine

Point = tuple[float, float]  # (lon, lat)

DAY_KNOWN_MAX_SILENCE_HOURS = 72.0  # After a longer silence the day of the passage is not known


class _Sea(NamedTuple):
    border: tuple[Point, ...]  # Over land, from the last point of the line back to the first
    max_silence_hours: float
    other_exit: Optional[Polygon] = None


_SEAS: dict[str, _Sea] = {
    "Strait of Hormuz": _Sea(
        border=((56.2, 27.6), (52.0, 31.0), (47.0, 31.5), (46.5, 28.0), (51.0, 23.0), (55.7, 24.0), (56.1, 25.3)),
        max_silence_hours=720.0,
    ),
    "Turkish Straits (Bosporus)": _Sea(
        border=((29.6, 41.02), (31.2, 40.9), (42.5, 40.5), (43.0, 48.0), (27.0, 48.0), (27.0, 42.0), (28.3, 41.3)),
        max_silence_hours=720.0,
    ),
    "Strait of Gibraltar": _Sea(
        # The Mediterranean and the Black Sea
        border=(
            (-3.0, 34.0), (9.0, 33.0), (19.0, 29.5), (32.0, 30.9), (37.5, 31.0), (37.5, 37.5),
            (43.0, 40.5), (43.0, 48.0), (20.0, 48.0), (8.0, 46.5), (2.0, 43.8), (-1.5, 41.0), (-4.5, 38.0),
        ),
        max_silence_hours=240.0,
        other_exit=Polygon([(30.0, 31.2), (30.0, -40.0), (180.0, -40.0), (180.0, 31.2)]),
    ),
}

# Two ways lead into the Baltic, so after hours of silence nobody knows which one a ship took
_MAX_SILENCE_HOURS = {"Great Belt": 6.0, "Oresund": 6.0}


def build_passage_line(chokepoint_id: int, name: str, points: tuple[Point, ...]) -> PassageLine:
    sea = _SEAS.get(name)
    if sea is None:
        return PassageLine(chokepoint_id, points, max_silence_hours=_MAX_SILENCE_HOURS.get(name, 24.0))
    return PassageLine(
        chokepoint_id,
        points,
        sea=Polygon([*points, *sea.border]),
        other_exit=sea.other_exit,
        max_silence_hours=sea.max_silence_hours,
    )
