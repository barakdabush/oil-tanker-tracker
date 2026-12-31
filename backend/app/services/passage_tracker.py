"""Find the ships that passed a chokepoint: heard on one side of its line, then on the other side.

Entering an area around a strait is not a passage: ships anchor, bunker and turn there. So a ship counts
only when it crossed the line and was heard clear of it. A ship that turns back at the line does not count.

One position beyond the line is enough. In a week of real tracks (13-19 Dec 2026) 2 of 1,013 ships were
heard back on the old side right after it, and we often lose a ship soon after it passed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional, Sequence

from shapely.geometry import Point
from shapely.prepared import prep

from app.types.chokepoints import Passage, PassageLine, ShipPosition
from app.utils.geo import NAUTICAL_MILE_KM, haversine_km

CLEAR_OF_LINE_KM = 3.0
_MAX_SPEED_KNOTS = 30.0
_POSITION_ERROR_KM = 2.0


@dataclass
class _Crossing:
    """A ship is over the line, but not yet counted."""

    net: int  # +1 in, -1 out
    passed_at: datetime
    silence_hours: float
    draft: Optional[float]


@dataclass
class _Ship:
    last: ShipPosition
    crossings: dict[int, _Crossing] = field(default_factory=dict)


class _Line:
    """A line with what is needed to test many positions quickly."""

    def __init__(self, line: PassageLine):
        self.line = line
        self.segments = list(zip(line.points, line.points[1:]))
        lons, lats = zip(*line.points)
        self.box = (min(lons), min(lats), max(lons), max(lats))
        self.sea_box = line.sea.bounds if line.sea else None
        self._sea = prep(line.sea) if line.sea else None
        self._other_exit = prep(line.other_exit) if line.other_exit else None

    def crossing(self, a: ShipPosition, b: ShipPosition) -> int:
        """+1 when the ship went in between two positions, -1 when it went out, 0 when neither."""
        crossed = self._crossed_into_sea(a, b) if self.line.sea else self._crossed_line(a, b)
        if not crossed:
            return 0
        hours = (b.time - a.time).total_seconds() / 3600.0
        if hours > self.line.max_silence_hours:
            return 0
        km = self.distance_km(a) + self.distance_km(b) if self.line.sea else haversine_km(a.lat, a.lon, b.lat, b.lon)
        if km - _POSITION_ERROR_KM > hours * _MAX_SPEED_KNOTS * NAUTICAL_MILE_KM:
            return 0
        return crossed

    def _crossed_into_sea(self, a: ShipPosition, b: ShipPosition) -> int:
        was_in, is_in = self._in_sea(a), self._in_sea(b)
        if was_in == is_in:
            return 0
        outside = a if is_in else b
        if self._other_exit and self._other_exit.contains(Point(outside.lon, outside.lat)):
            return 0
        return 1 if is_in else -1

    def _in_sea(self, position: ShipPosition) -> bool:
        west, south, east, north = self.sea_box
        if not (west <= position.lon <= east and south <= position.lat <= north):
            return False
        return self._sea.contains(Point(position.lon, position.lat))

    def _crossed_line(self, a: ShipPosition, b: ShipPosition) -> int:
        west, south, east, north = self.box
        if max(a.lon, b.lon) < west or min(a.lon, b.lon) > east or max(a.lat, b.lat) < south or min(a.lat, b.lat) > north:
            return 0
        if abs(a.lon - b.lon) > 180:  # Over the date line
            return 0
        net = 0
        for start, end in self.segments:
            was_left, is_left = _is_left(start, end, a.lon, a.lat), _is_left(start, end, b.lon, b.lat)
            if was_left == is_left:
                continue
            ship_start, ship_end = (a.lon, a.lat), (b.lon, b.lat)
            if _is_left(ship_start, ship_end, *start) != _is_left(ship_start, ship_end, *end):
                net += 1 if is_left else -1
        return net

    def distance_km(self, position: ShipPosition) -> float:
        """Exact near the line, where it decides; an estimate far away."""
        shrink = math.cos(math.radians(position.lat))
        nearest = min(self.segments, key=lambda s: _nearest_on(s, position, shrink)[0])
        _, lon, lat = _nearest_on(nearest, position, shrink)
        return haversine_km(position.lat, position.lon, lat, lon)


def _is_left(start: tuple[float, float], end: tuple[float, float], lon: float, lat: float) -> bool:
    return (end[0] - start[0]) * (lat - start[1]) - (end[1] - start[1]) * (lon - start[0]) > 0


def _nearest_on(segment, position: ShipPosition, shrink: float) -> tuple[float, float, float]:
    """(squared distance, lon, lat) of the nearest point of a segment."""
    (x1, y1), (x2, y2) = segment
    dx, dy = (x2 - x1) * shrink, y2 - y1
    px, py = (position.lon - x1) * shrink, position.lat - y1
    share = max(0.0, min(1.0, (px * dx + py * dy) / (dx * dx + dy * dy)))
    lon, lat = x1 + share * (x2 - x1), y1 + share * (y2 - y1)
    return ((position.lon - lon) * shrink) ** 2 + (position.lat - lat) ** 2, lon, lat


def lines_on_route(lines: Iterable[PassageLine], route: Sequence[tuple[float, float]]) -> list[tuple[int, bool]]:
    """(chokepoint id, inward) of each line that a route of (lat, lon) points goes through, in route order.

    A route that starts or ends at a line, or goes over it and back, does not count.
    """
    points = [ShipPosition(None, lat, lon) for lat, lon in route]
    found = []
    for line in map(_Line, lines):
        steps = [line._crossed_line(a, b) for a, b in zip(points, points[1:])]
        net = sum(steps)
        if net and min(line.distance_km(points[0]), line.distance_km(points[-1])) >= CLEAR_OF_LINE_KM:
            first = next(index for index, step in enumerate(steps) if step)
            found.append((first, line.line.chokepoint_id, net > 0))
    return [(chokepoint_id, inward) for _, chokepoint_id, inward in sorted(found)]


class PassageTracker:
    """Takes the positions of ships in the order of time, and says when one has passed a line."""

    def __init__(self, lines: Iterable[PassageLine]):
        self._lines = [_Line(line) for line in lines]
        self._ships: dict[int, _Ship] = {}

    def knows(self, mmsi: int) -> bool:
        return mmsi in self._ships

    def forget_silent_since(self, limit: datetime) -> None:
        self._ships = {mmsi: ship for mmsi, ship in self._ships.items() if ship.last.time >= limit}

    def add(self, mmsi: int, position: ShipPosition) -> list[Passage]:
        ship = self._ships.get(mmsi)
        if ship is None:
            self._ships[mmsi] = _Ship(position)
            return []
        if position.time <= ship.last.time:
            return []
        passages = []
        for line in self._lines:
            passage = self._check(line, ship, position)
            if passage:
                passages.append(passage)
        ship.last = position
        return passages

    def _check(self, line: _Line, ship: _Ship, position: ShipPosition) -> Optional[Passage]:
        chokepoint_id = line.line.chokepoint_id
        pending = ship.crossings.get(chokepoint_id)
        crossed = line.crossing(ship.last, position)
        if crossed:
            net = crossed + (pending.net if pending else 0)
            if net == 0:  # Turned back
                ship.crossings.pop(chokepoint_id, None)
                return None
            pending = ship.crossings[chokepoint_id] = _new_crossing(line, ship.last, position, 1 if net > 0 else -1)
        if pending is None:
            return None
        if line.distance_km(position) < CLEAR_OF_LINE_KM:
            return None
        del ship.crossings[chokepoint_id]
        return Passage(chokepoint_id, pending.passed_at, pending.net > 0, pending.silence_hours, pending.draft)


def _new_crossing(line: _Line, before: ShipPosition, after: ShipPosition, net: int) -> _Crossing:
    km_before, km_after = line.distance_km(before), line.distance_km(after)
    share = km_before / (km_before + km_after) if km_before + km_after else 0.5
    seconds = (after.time - before.time).total_seconds()
    return _Crossing(
        net=net,
        passed_at=before.time + timedelta(seconds=round(share * seconds)),
        silence_hours=round(seconds / 3600.0, 2),
        draft=before.draft if before.draft is not None else after.draft,
    )
