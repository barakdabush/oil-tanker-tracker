"""Rebuild `port_berthings` for days before `vessel_state_history` existed, from stored positions.

The live classifier judges each tanker's latest position every 5 minutes and logs a
state interval on every change. This replay does the same over the stored track:

* the track is sampled at the classifier's 5-minute cadence (the latest position of
  each 5-minute slot), and each sample is classified with the very same rules
  (`classify_position`, including the 3 h locked-berth / anchor-swing kinematics);
* consecutive samples with the same state and port form one interval; a silence longer
  than `DARK_AGE_HOURS` keeps the last state for those 6 hours (as live, where a ship
  only turns dark once its last report is 6 hours old) and then becomes a `dark` interval;
* `find_berthings` then groups the intervals into calls exactly as for live rows.

Rows are written with `source='replay'`. Only states that matter for port calls are
kept apart: every state outside a port becomes `underway`.
"""

from __future__ import annotations

import logging
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import func, select, text

from app.database import async_session
from app.models import Port
from app.services.port_stats_backfill import ZoneIndex, classify_position
from app.services.port_wait_tracker import WAIT_CONTEXT, berthing_row, upsert_berthings
from app.services.vessel_state_classifier import DARK_AGE_HOURS, KINEMATICS_WINDOW_HOURS, compute_stationary_kinematics
from app.utils.geo import KNOWN_SPEED_SQL
from app.utils.port_calls import IN_PORT_STATES, Berthing, StateInterval, find_berthings
from app.utils.port_zones import is_small_barge_or_harbor_craft

logger = logging.getLogger(__name__)

CLASSIFIER_CADENCE_SECONDS = 5 * 60
OUTSIDE_PORT_STATE = "underway"
SILENT_STATE = "dark"
SLOW_KNOTS = 1.5  # the live classifier computes kinematics only at or below this speed
MMSI_CHUNK = 40
WINDOW = timedelta(days=30)


def _heading(row) -> Optional[float]:
    for value in (row.heading, row.course):
        if value is not None and 0.0 <= value < 360.0:
            return float(value)
    return None


def classify_track(rows: Iterable, zones: ZoneIndex, small_craft: bool) -> list[tuple[datetime, str, Optional[int]]]:
    """`[(time, state, port_id)]` for one vessel's positions (ordered by time), one per 5-minute slot."""
    rows = list(rows)
    window: deque = deque()
    samples: list[tuple[datetime, str, Optional[int]]] = []
    for i, row in enumerate(rows):
        ts = row.time.timestamp()
        window.append((ts, float(row.latitude), float(row.longitude), _heading(row)))
        while window and window[0][0] < ts - KINEMATICS_WINDOW_HOURS * 3600.0:
            window.popleft()
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt is not None and int(nxt.time.timestamp() // CLASSIFIER_CADENCE_SECONDS) == int(ts // CLASSIFIER_CADENCE_SECONDS):
            continue  # a later position in the same 5-minute slot is the one the classifier would see

        # An unknown speed could be a stopped ship: the check with kinematics decides
        state, port_id = classify_position(
            zones, row.latitude, row.longitude, row.speed or 0.0, row.nav_status, small_craft
        )
        if state in IN_PORT_STATES and (row.speed is None or row.speed <= SLOW_KNOTS):
            kin = compute_stationary_kinematics(list(window))
            if kin is not None or row.speed is None:
                state, port_id = classify_position(
                    zones, row.latitude, row.longitude, row.speed, row.nav_status, small_craft, kin
                )
        if state not in IN_PORT_STATES or port_id is None:
            state, port_id = OUTSIDE_PORT_STATE, None
        samples.append((row.time, state, port_id))
    return samples


def intervals_from_track(samples: list[tuple[datetime, str, Optional[int]]]) -> list[StateInterval]:
    """State intervals from classified samples, with `dark` intervals for silences over 6 hours."""
    silence = timedelta(hours=DARK_AGE_HOURS)
    intervals: list[StateInterval] = []
    current: Optional[tuple[str, Optional[int], datetime]] = None  # (state, port, started_at)
    prev_time: Optional[datetime] = None

    def close(at: datetime) -> None:
        intervals.append(StateInterval(current[0], current[1], current[2], at))

    for t, state, port_id in samples:
        if prev_time is not None and t - prev_time > silence:
            dark_from = prev_time + silence
            close(dark_from)
            current = (SILENT_STATE, None, dark_from)
        if current is None:
            current = (state, port_id, t)
        elif (state, port_id) != current[:2]:
            close(t)
            current = (state, port_id, t)
        prev_time = t
    if current is not None:
        intervals.append(StateInterval(current[0], current[1], current[2], None))
    return intervals


def replay_vessel_berthings(rows: Iterable, zones: ZoneIndex, small_craft: bool) -> list[Berthing]:
    return find_berthings(intervals_from_track(classify_track(rows, zones, small_craft)))


async def _load_zones(session) -> ZoneIndex:
    rows = (
        await session.execute(
            select(
                Port.id,
                Port.latitude,
                Port.longitude,
                func.ST_AsGeoJSON(Port.berth_boundary),
                func.ST_AsGeoJSON(Port.anchorage_boundary),
            ).order_by(Port.id.asc())
        )
    ).all()
    return ZoneIndex.from_rows([tuple(r) for r in rows])


async def _replay_window(session, zones: ZoneIndex, mmsis: list[int], start: datetime, end: datetime) -> list[dict]:
    attrs = {
        a.mmsi: a
        for a in (
            await session.execute(
                text("SELECT mmsi, length, beam, dwt FROM vessels WHERE mmsi = ANY(:ids)"), {"ids": mmsis}
            )
        ).all()
    }
    positions = (
        await session.execute(
            text(
                f"""
                SELECT mmsi, time, latitude, longitude, {KNOWN_SPEED_SQL} AS speed, nav_status, heading, course
                FROM vessel_positions
                WHERE mmsi = ANY(:ids) AND time >= :a AND time < :b
                ORDER BY mmsi, time
                """
            ),
            {"ids": mmsis, "a": start - WAIT_CONTEXT, "b": end},
        )
    ).all()
    by_mmsi: dict[int, list] = {}
    for p in positions:
        by_mmsi.setdefault(p.mmsi, []).append(p)

    rows: list[dict] = []
    for mmsi, track in by_mmsi.items():
        a = attrs.get(mmsi)
        small = bool(a and is_small_barge_or_harbor_craft(a.length, a.dwt, a.beam))
        for b in replay_vessel_berthings(track, zones, small):
            if start <= b.berth_start < end:
                rows.append(berthing_row(mmsi, b, source="replay"))
    return rows


async def replay_berthings(start: date, end: date, dry_run: bool = False) -> dict:
    """Replay berthings whose berth started in `[start, end)` (UTC days) from stored positions."""
    t_start = datetime.combine(start, datetime.min.time(), timezone.utc)
    t_end = datetime.combine(end, datetime.min.time(), timezone.utc)
    async with async_session() as session:
        zones = await _load_zones(session)
        mmsis = list(
            (
                await session.execute(
                    text("SELECT DISTINCT mmsi FROM vessel_positions WHERE time >= :a AND time < :b"),
                    {"a": t_start, "b": t_end},
                )
            ).scalars()
        )

    found = written = 0
    w_start = t_start
    while w_start < t_end:
        w_end = min(w_start + WINDOW, t_end)
        for i in range(0, len(mmsis), MMSI_CHUNK):
            async with async_session() as session:
                rows = await _replay_window(session, zones, mmsis[i : i + MMSI_CHUNK], w_start, w_end)
                found += len(rows)
                if rows and not dry_run:
                    written += await upsert_berthings(session, rows)
                    await session.commit()
        logger.info(f"replayed {w_start:%Y-%m-%d}..{w_end:%Y-%m-%d}: {found} berthings so far")
        w_start = w_end
    return {"from": start.isoformat(), "to": end.isoformat(), "vessels": len(mmsis), "berthings": found, "written": written}
