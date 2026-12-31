"""The chokepoints on a ship's journey: the counted ones, and the probable ones of its silences."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chokepoint, ChokepointPassage
from app.schemas import RouteLeg
from app.services.estimated_route import estimate_route, other_route
from app.services.passage_monitor import load_lines
from app.services.passage_tracker import lines_on_route
from app.types.chokepoints import PassageLine

# The names that the sea-lane network gives to passages it can route around
_AVOIDABLE = {
    "Suez Canal": "suez",
    "Bab el-Mandeb": "babalmandab",
    "Panama Canal": "panama",
    "Strait of Malacca": "malacca",
    "Sunda Strait": "sunda",
    "Cape of Good Hope": "south_africa",
}
_MAX_AVOIDED = 2  # Passages avoided at once, such as Suez and then Panama


def estimated_passages(track: Sequence, lines: Sequence[PassageLine], chokepoints: dict) -> list[dict]:
    """The lines on the likely sea route of each silence. Slow, so call it off the event loop."""
    found = []
    for before, after in pairwise(track):
        hours = (after.time - before.time).total_seconds() / 3600.0
        if hours <= 0:
            continue
        leg = RouteLeg(
            from_lat=before.latitude, from_lon=before.longitude,
            to_lat=after.latitude, to_lon=after.longitude, hours=hours,
        )
        route = estimate_route(leg)
        passed = lines_on_route(lines, route) if route else []
        others = _other_ways(leg, [chokepoints[chokepoint_id] for chokepoint_id, _ in passed], lines, chokepoints)
        here = []
        for chokepoint_id, inward in passed:
            here.append(
                {
                    **_passage(chokepoints[chokepoint_id], inward),
                    "estimated": True,
                    "silent_from": before.time,
                    "silent_to": after.time,
                    "other_way_possible": any(chokepoint_id not in way for way in others),
                }
            )
        _add_or_ways(here, others, chokepoints)
        found += here
    return found


def _add_or_ways(passages: list[dict], ways: Sequence[list[int]], chokepoints: dict) -> None:
    """Name what each other way goes through instead, after the last passage of the silence that it puts in doubt."""
    shortest = {passage["chokepoint_id"] for passage in passages}
    instead = dict.fromkeys(tuple(chokepoints[i].name for i in way if i not in shortest) for way in ways)
    instead.pop((), None)
    doubtful = [passage for passage in passages if passage["other_way_possible"]]
    if instead and doubtful:
        doubtful[-1]["or_ways"] = [list(names) for names in instead]


def _other_ways(leg: RouteLeg, passed: Sequence, lines: Sequence[PassageLine], chokepoints: dict) -> list[list[int]]:
    """The lines on each route that goes around one of the ``passed`` chokepoints and also fits.

    When such a route takes another passage that can be avoided, the way around both is searched too.
    """
    queue = [frozenset([c.name]) for c in passed if c.name in _AVOIDABLE]
    tried, ways = set(), []
    for avoided in queue:  # Grows while it is read
        if avoided in tried:
            continue
        tried.add(avoided)
        route = other_route(leg, *sorted(_AVOIDABLE[name] for name in avoided))
        if not route:
            continue
        way = [chokepoint_id for chokepoint_id, _ in lines_on_route(lines, route)]  # In the order sailed
        names = {chokepoints[chokepoint_id].name for chokepoint_id in way}
        if names & avoided:
            continue
        ways.append(way)
        if len(avoided) < _MAX_AVOIDED:
            queue += [avoided | {name} for name in sorted(names & _AVOIDABLE.keys())]
    return ways


def _passage(chokepoint, inward: bool) -> dict:
    return {
        "chokepoint_id": chokepoint.id,
        "name": chokepoint.name,
        "direction": chokepoint.inward_label if inward else chokepoint.outward_label,
    }


async def _counted_passages(session: AsyncSession, mmsis: Sequence[int], since: datetime, chokepoints: dict) -> list[dict]:
    rows = await session.execute(
        select(ChokepointPassage.chokepoint_id, ChokepointPassage.inward, ChokepointPassage.passed_at)
        .where(ChokepointPassage.mmsi.in_(mmsis), ChokepointPassage.passed_at >= since)
    )
    return [
        {**_passage(chokepoints[r.chokepoint_id], r.inward), "estimated": False, "time": r.passed_at}
        for r in rows
        if r.chokepoint_id in chokepoints
    ]


def _is_counted(estimate: dict, counted: Sequence[dict]) -> bool:
    return any(
        passage["chokepoint_id"] == estimate["chokepoint_id"]
        and estimate["silent_from"] <= passage["time"] <= estimate["silent_to"]
        for passage in counted
    )


def place_on_steps(steps: list[dict], passages: Sequence[dict]) -> None:
    """Each passage goes to the last step that began before it."""
    for passage in sorted(passages, key=lambda p: p.get("time") or p["silent_from"]):
        moment = passage.get("time") or passage["silent_from"]
        step = next((s for s in reversed(steps) if s["start_time"] <= moment), steps[0])
        step.setdefault("passages", []).append(passage)


async def add_passages(
    session: AsyncSession, steps: list[dict], track: Sequence, mmsis: Sequence[int], since: datetime
) -> None:
    """Put the chokepoints of one ship's ``track`` on the ``steps`` of its journey."""
    if not steps:
        return
    lines = await load_lines(session)
    rows = await session.execute(
        select(Chokepoint.id, Chokepoint.name, Chokepoint.inward_label, Chokepoint.outward_label)
    )
    chokepoints = {row.id: row for row in rows}
    counted = await _counted_passages(session, mmsis, since, chokepoints)
    estimates = await asyncio.to_thread(estimated_passages, track, lines, chokepoints)
    place_on_steps(steps, [*counted, *(e for e in estimates if not _is_counted(e, counted))])
