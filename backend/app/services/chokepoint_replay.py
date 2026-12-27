"""Show what one count of a chokepoint is made of: its line, the counted passages and those ships' tracks.

The passages are the stored ones that the counts add up, never worked out again, so a replay ends on the
same numbers as the chart.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chokepoint, ChokepointPassage, Vessel, VesselPosition
from app.schemas.chokepoint import ChokepointReplay, CountedPassage
from app.schemas.vessel import VesselReplayTrack
from app.services.chokepoint_traffic import _load_heard_days
from app.services.passage_lines import DAY_KNOWN_MAX_SILENCE_HOURS, side_points
from app.services.passage_monitor import load_lines
from app.services.sanctions import ShipDetails, find_sanctions
from app.services.ship_records import of_shown_ship
from app.services.vessel_replay import REPLAY_SHIP_COLUMNS, build_replay_track, downsample_track
from app.utils.geo import despike_positions, is_valid_coordinate

_PAD_HOURS = 2.0
_MAX_POINTS_PER_SHIP = 600
_DAYS_FOR_USUAL = 35  # Days that say how many ships we normally hear near the line


async def get_chokepoint_replay(
    db: AsyncSession, chokepoint_id: int, day: Optional[date], now: Optional[datetime] = None
) -> Optional[ChokepointReplay]:
    """One UTC day as in the chart, or the last 24 hours as on the card."""
    now = now or datetime.now(timezone.utc)
    chokepoint = await db.get(Chokepoint, chokepoint_id)
    if chokepoint is None or chokepoint.passage_line is None:
        return None
    await db.execute(text("SET LOCAL statement_timeout = '20s'"))
    line = next(line for line in await load_lines(db) if line.chokepoint_id == chokepoint_id)
    if day is None:
        start, end = now - timedelta(hours=24), now
    else:
        start = datetime.combine(day, datetime.min.time(), timezone.utc)
        end = start + timedelta(days=1)

    passages = await _load_passages(db, chokepoint_id, start, end)
    heard_day = day or now.date() - timedelta(days=1)
    heard = await _load_heard_days(db, heard_day - timedelta(days=_DAYS_FOR_USUAL))
    inward_side, outward_side = side_points(line)
    return ChokepointReplay(
        id=chokepoint.id,
        name=chokepoint.name,
        inward_label=chokepoint.inward_label,
        outward_label=chokepoint.outward_label,
        line=[(lat, lon) for lon, lat in line.points],
        inward_side=inward_side[::-1],
        outward_side=outward_side[::-1],
        start_time=start,
        end_time=end,
        few_heard=heard_day not in heard.get(chokepoint_id, set()),
        passages=passages,
        vessels=await _load_tracks(db, passages, start, end),
    )


async def _load_passages(db: AsyncSession, chokepoint_id: int, start: datetime, end: datetime) -> list[CountedPassage]:
    rows = await db.execute(
        select(
            ChokepointPassage.mmsi,
            ChokepointPassage.passed_at,
            ChokepointPassage.inward,
            ChokepointPassage.silence_hours,
        )
        .where(
            ChokepointPassage.chokepoint_id == chokepoint_id,
            ChokepointPassage.passed_at >= start,
            ChokepointPassage.passed_at < end,
            ChokepointPassage.silence_hours <= DAY_KNOWN_MAX_SILENCE_HOURS,
            of_shown_ship(ChokepointPassage.mmsi),
        )
        .order_by(ChokepointPassage.passed_at)
    )
    return [CountedPassage(**row._mapping) for row in rows.all()]


async def _load_tracks(
    db: AsyncSession, passages: list[CountedPassage], start: datetime, end: datetime
) -> list[VesselReplayTrack]:
    """Only the counted ships. A ship that was silent at the line is also read that much before and after."""
    if not passages:
        return []
    mmsis = sorted({passage.mmsi for passage in passages})
    pad = timedelta(hours=max(passage.silence_hours for passage in passages) + _PAD_HOURS)
    rows = await db.execute(
        select(
            VesselPosition.mmsi,
            VesselPosition.time,
            VesselPosition.latitude,
            VesselPosition.longitude,
            VesselPosition.speed,
            VesselPosition.course,
            *REPLAY_SHIP_COLUMNS,
        )
        .join(Vessel, Vessel.mmsi == VesselPosition.mmsi)
        .where(VesselPosition.mmsi.in_(mmsis), VesselPosition.time.between(start - pad, end + pad))
        .order_by(VesselPosition.mmsi, VesselPosition.time)
    )
    positions: dict[int, list] = {}
    for row in rows.all():
        if is_valid_coordinate(row.latitude, row.longitude):
            positions.setdefault(row.mmsi, []).append(row)

    ships = {mmsi: track[0] for mmsi, track in positions.items()}
    sanctions = await find_sanctions(
        db, [ShipDetails(mmsi, ship.imo, ship.name, ship.callsign) for mmsi, ship in ships.items()]
    )
    return [
        build_replay_track(
            mmsi,
            ships[mmsi],
            downsample_track(despike_positions(track)[0], _MAX_POINTS_PER_SHIP),
            sanctions.get(mmsi),
        )
        for mmsi, track in positions.items()
    ]
