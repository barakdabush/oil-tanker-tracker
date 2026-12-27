"""Backfill ``port_daily_stats`` for past days by replaying the vessel-state rules on stored positions.

The live classifier writes one snapshot per day (the last 5-minute run of the UTC day wins).
This replay reproduces that snapshot at 24:00 UTC of each historical day:

* every vessel whose latest position is <= 6 h old at the snapshot is classified with the very same
  rules as the live classifier (``classify_vessel_state_with_reason``), using the position's speed,
  nav status and the 3 h locked-berth / anchor-swing kinematics;
* ``anchored_waiting`` / ``at_port`` vessels are counted per port;
* wait hours = time since the vessel's contiguous presence in that port area began (positions that
  fall inside the port area with gaps <= 6 h), looked back up to ``LOOKBACK_DAYS``.

Differences from live (rows are tagged ``data_source='backfill'``):
* no dark-gap / STS / cargo-status inputs (irrelevant for in-port states);
* older days were captured with a much smaller vessel footprint - see ``data_coverage_daily``;
* utilisation uses the peak over all known days, not a rolling 90-day peak.

Days with no positions are *blind* and are never backfilled. Live rows are never overwritten.
"""

from __future__ import annotations

import asyncio
import logging
import math
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import Port, PortDailyStat
from app.services.data_coverage import refresh_coverage
from app.services.vessel_state_classifier import (
    ANCHORAGE_RADIUS_KM,
    DARK_AGE_HOURS,
    KINEMATICS_WINDOW_HOURS,
    classify_vessel_state_with_reason,
    compute_stationary_kinematics,
)
from app.utils.geo import KNOWN_SPEED_SQL, haversine_km
from app.utils.port_zones import is_commercial_tanker, is_small_barge_or_harbor_craft, parse_geojson_zone, point_in_zone

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 8
MAX_RUN_GAP_HOURS = 6.0
LONG_WAIT_HOURS = 168.0
IN_PORT_STATES = ("at_port", "anchored_waiting")


@dataclass
class ZoneIndex:
    """Port polygons first; point-radius fallback only for ports without polygons (same as live)."""

    polygon_ports: list = field(default_factory=list)  # (pid, berth_zone, anchorage_zone)
    radius_ports: list = field(default_factory=list)  # (pid, lat, lon)

    @classmethod
    def from_rows(cls, rows: Iterable[tuple]) -> "ZoneIndex":
        z = cls()
        for pid, plat, plon, berth_json, anch_json in rows:
            berth = parse_geojson_zone(berth_json) if berth_json else None
            anch = parse_geojson_zone(anch_json) if anch_json else None
            if berth is not None or anch is not None:
                z.polygon_ports.append((pid, berth, anch))
            else:
                z.radius_ports.append((pid, plat, plon))
        return z

    def locate(self, lat: float, lon: float):
        berth_pid = anch_pid = nearest_pid = None
        nearest_km: Optional[float] = None
        for pid, berth, anch in self.polygon_ports:
            if berth is not None and point_in_zone(lon, lat, berth):
                berth_pid = pid
                break
            if anch_pid is None and anch is not None and point_in_zone(lon, lat, anch):
                anch_pid = pid
        if berth_pid is None and anch_pid is None:
            for pid, plat, plon in self.radius_ports:
                if abs(lat - plat) > 0.45:
                    continue
                if abs(lon - plon) > 0.45 / max(0.2, math.cos(math.radians(plat))):
                    continue
                d = haversine_km(lat, lon, plat, plon)
                if nearest_km is None or d < nearest_km:
                    nearest_km, nearest_pid = d, pid
        return berth_pid, anch_pid, nearest_pid, nearest_km


def classify_position(
    zones: ZoneIndex,
    lat: float,
    lon: float,
    speed: Optional[float],
    nav_status: Optional[int],
    small_craft: bool = False,
    kinematics=None,
) -> tuple[str, Optional[int]]:
    berth_pid, anch_pid, near_pid, near_km = zones.locate(lat, lon)
    state, pid, _ = classify_vessel_state_with_reason(
        age_hours=0.0,
        speed=speed,
        nav_status=nav_status,
        cargo_status="unknown",
        is_dark=False,
        in_active_sts=False,
        nearest_port_id=near_pid,
        nearest_port_dist_km=near_km,
        berth_zone_port_id=berth_pid,
        anchorage_zone_port_id=anch_pid,
        is_small_craft=small_craft,
        kinematics=kinematics,
    )
    return state, pid


def presence_start(
    samples: list[tuple[float, Optional[int]]],
    port_id: int,
    max_gap_hours: float = MAX_RUN_GAP_HOURS,
) -> Optional[float]:
    """Epoch of the first sample of the trailing contiguous run inside ``port_id``'s port area.

    ``samples`` are ``(epoch, port_id_or_None)`` ordered by time (None = not in any port area).
    Returns None when the last sample is not in that port area.
    """
    if not samples or samples[-1][1] != port_id:
        return None
    start = samples[-1][0]
    prev_ts = samples[-1][0]
    for ts, pid in reversed(samples[:-1]):
        if pid != port_id or (prev_ts - ts) > max_gap_hours * 3600.0:
            break
        start = ts
        prev_ts = ts
    return start


def aggregate_port_counts(per_port: dict[int, dict[str, list[float]]]) -> dict[int, dict]:
    """Same maths as the live classifier's daily upsert (utilisation filled in later)."""
    out: dict[int, dict] = {}
    for pid, counts in per_port.items():
        berthed = len(counts["berthed"])
        anchored = len(counts["anchored"])
        active = [w for w in counts["anchored"] if w < LONG_WAIT_HOURS]
        src = active if active else counts["anchored"]
        out[pid] = {
            "berthed_count": berthed,
            "anchored_waiting_count": anchored,
            "avg_wait_hours": round(sum(counts["anchored"]) / anchored, 2) if anchored else None,
            "median_wait_hours": round(float(statistics.median(src)), 2) if src else None,
        }
    return out


async def _load_candidates(session, zones: ZoneIndex, moment: datetime) -> list:
    """The last position before ``moment`` of every ship that could be in a port area then."""
    latest = (
        await session.execute(
            text(
                f"""
                SELECT DISTINCT ON (mmsi) mmsi, time, latitude, longitude, {KNOWN_SPEED_SQL} AS speed, nav_status
                FROM vessel_positions
                WHERE time >= :a AND time < :t
                ORDER BY mmsi, time DESC
                """
            ),
            {"a": moment - timedelta(hours=DARK_AGE_HOURS), "t": moment},
        )
    ).all()

    def find() -> list:
        # Without the movement of the ship. An unknown speed could be a stopped ship: the full check decides
        candidates = []
        for r in latest:
            state, pid = classify_position(zones, r.latitude, r.longitude, r.speed or 0.0, r.nav_status)
            if state in IN_PORT_STATES and pid is not None:
                candidates.append(r)
        return candidates

    return await asyncio.to_thread(find)


async def _load_attributes(session, ids: list[int]) -> dict:
    rows = await session.execute(
        text("SELECT mmsi, imo, length, beam, dwt, dwt_source, callsign, is_other_ship, superseded_by_mmsi FROM vessels WHERE mmsi = ANY(:ids)"), {"ids": ids}
    )
    return {a.mmsi: a for a in rows}


async def _load_tracks(session, ids: list[int], start: datetime, end: datetime) -> dict[int, list]:
    rows = await session.execute(
        text(
            f"""
            SELECT mmsi, time, latitude, longitude, {KNOWN_SPEED_SQL} AS speed, nav_status, heading, course
            FROM vessel_positions
            WHERE mmsi = ANY(:ids) AND time >= :a AND time < :t
            ORDER BY mmsi, time
            """
        ),
        {"ids": ids, "a": start, "t": end},
    )
    tracks: dict[int, list] = {}
    for h in rows:
        tracks.setdefault(h.mmsi, []).append(h)
    return tracks


def _is_small(attributes) -> bool:
    return bool(attributes and is_small_barge_or_harbor_craft(attributes.length, attributes.dwt, attributes.beam))


def _state_at(zones: ZoneIndex, r, small: bool, track: list, moment: datetime) -> tuple[str, Optional[int]]:
    """State and port of a candidate, with its movement over the hours before ``moment`` as the live classifier does."""
    kin = None
    if r.speed is None or r.speed <= 1.5:
        kin_cut = moment.timestamp() - KINEMATICS_WINDOW_HOURS * 3600.0
        samples = []
        for h in track:
            ts = h.time.timestamp()
            if ts < kin_cut:
                continue
            hdg = h.heading if (h.heading is not None and 0.0 <= h.heading < 360.0) else (
                h.course if (h.course is not None and 0.0 <= h.course < 360.0) else None
            )
            samples.append((ts, float(h.latitude), float(h.longitude), hdg))
        kin = compute_stationary_kinematics(samples) if samples else None
    return classify_position(zones, r.latitude, r.longitude, r.speed, r.nav_status, small, kin)


async def load_zones(session) -> ZoneIndex:
    """The port areas of today."""
    rows = await session.execute(
        select(
            Port.id,
            Port.latitude,
            Port.longitude,
            func.ST_AsGeoJSON(Port.berth_boundary),
            func.ST_AsGeoJSON(Port.anchorage_boundary),
        ).order_by(Port.id.asc())
    )
    return ZoneIndex.from_rows([tuple(r) for r in rows])


async def replay_day(session, zones: ZoneIndex, day: date) -> dict[int, dict]:
    """Return per-port aggregates (without utilisation) for the snapshot at 24:00 UTC of ``day``."""
    t_end = datetime.combine(day + timedelta(days=1), datetime.min.time(), timezone.utc)
    candidates = await _load_candidates(session, zones, t_end)
    if not candidates:
        return {}
    ids = [r.mmsi for r in candidates]
    attrs = await _load_attributes(session, ids)
    tracks = await _load_tracks(session, ids, t_end - timedelta(days=LOOKBACK_DAYS), t_end)

    per_port: dict[int, dict[str, list[float]]] = {}
    for r in candidates:
        small = _is_small(attrs.get(r.mmsi))
        track = tracks.get(r.mmsi, [])
        state, pid = _state_at(zones, r, small, track, t_end)
        if state not in IN_PORT_STATES or pid is None:
            continue

        seq = []
        for h in track:
            st, spid = classify_position(zones, h.latitude, h.longitude, h.speed or 0.0, h.nav_status, small)
            seq.append((h.time.timestamp(), spid if st in IN_PORT_STATES else None))
        start = presence_start(seq, pid)
        wait_h = max(0.0, (t_end.timestamp() - start) / 3600.0) if start is not None else 0.0

        bucket = per_port.setdefault(pid, {"berthed": [], "anchored": []})
        bucket["berthed" if state == "at_port" else "anchored"].append(wait_h)

    return aggregate_port_counts(per_port)


async def count_ships_at(session, zones: ZoneIndex, moment: datetime) -> Counter:
    """``{(port id, state): ships}`` at one moment of the past, with the port areas in ``zones``.

    One ship counts once. Inland barges are left out, as in the live count of a port, but not in ``port_daily_stats``.
    """
    candidates = await _load_candidates(session, zones, moment)
    if not candidates:
        return Counter()
    ids = [r.mmsi for r in candidates]
    attrs = await _load_attributes(session, ids)
    tracks = await _load_tracks(session, ids, moment - timedelta(hours=KINEMATICS_WINDOW_HOURS), moment)

    def count() -> Counter:
        latest_by_ship: dict[int, object] = {}
        for r in sorted(candidates, key=lambda row: row.time):
            a = attrs.get(r.mmsi)
            if a is not None and is_commercial_tanker(
                a.length, a.beam, a.dwt, dwt_source=a.dwt_source, callsign=a.callsign, imo=a.imo, mmsi=a.mmsi,
                is_other_ship=a.is_other_ship,
            ):
                latest_by_ship[a.superseded_by_mmsi or r.mmsi] = r
        ships: Counter = Counter()
        for r in latest_by_ship.values():
            state, pid = _state_at(zones, r, _is_small(attrs.get(r.mmsi)), tracks.get(r.mmsi, []), moment)
            if state in IN_PORT_STATES and pid is not None:
                ships[(pid, state)] += 1
        return ships

    return await asyncio.to_thread(count)


async def backfill_range(start: date, end: date, dry_run: bool = False, overwrite_backfill: bool = False) -> dict:
    """Backfill missing days in ``start..end``. Never touches live rows or today."""
    today = datetime.now(timezone.utc).date()
    end = min(end, today - timedelta(days=1))
    coverage = await refresh_coverage(start, end)  # keeps the "blind days" ledger current first
    cov_by_day = {c["stat_date"]: c for c in coverage}

    async with async_session() as session:
        zones = await load_zones(session)

        existing = {
            r.d: r.src
            for r in (
                await session.execute(
                    text(
                        """
                        SELECT stat_date AS d,
                               CASE WHEN bool_or(data_source='live') THEN 'live' ELSE 'backfill' END AS src
                        FROM port_daily_stats WHERE stat_date BETWEEN :s AND :e GROUP BY 1
                        """
                    ),
                    {"s": start, "e": end},
                )
            ).all()
        }
        peak_rows = (
            await session.execute(
                text(
                    "SELECT port_id, MAX(berthed_count + anchored_waiting_count) AS peak "
                    "FROM port_daily_stats GROUP BY port_id"
                )
            )
        ).all()
        peaks = {r.port_id: int(r.peak or 0) for r in peak_rows}

        results: dict[date, dict[int, dict]] = {}
        skipped: dict[str, list[str]] = {"blind": [], "has_live": [], "has_backfill": []}
        d = start
        while d <= end:
            cov = cov_by_day.get(d)
            if cov and cov["status"] == "blind":
                skipped["blind"].append(d.isoformat())
            elif existing.get(d) == "live":
                skipped["has_live"].append(d.isoformat())
            elif existing.get(d) == "backfill" and not overwrite_backfill:
                skipped["has_backfill"].append(d.isoformat())
            else:
                results[d] = await replay_day(session, zones, d)
                logger.info("backfill %s: %d ports", d, len(results[d]))
            d += timedelta(days=1)

        for stats in results.values():
            for pid, s in stats.items():
                peaks[pid] = max(peaks.get(pid, 0), s["berthed_count"] + s["anchored_waiting_count"])

        rows = []
        for day, stats in results.items():
            for pid, s in stats.items():
                total = s["berthed_count"] + s["anchored_waiting_count"]
                peak = max(peaks.get(pid, 0), total, 1)
                rows.append(
                    dict(
                        port_id=pid,
                        stat_date=day,
                        berthed_count=s["berthed_count"],
                        anchored_waiting_count=s["anchored_waiting_count"],
                        avg_wait_hours=s["avg_wait_hours"],
                        median_wait_hours=s["median_wait_hours"],
                        utilization_pct=round(min(100.0, total / peak * 100.0), 1),
                        data_source="backfill",
                    )
                )

        if not dry_run and rows:
            for i in range(0, len(rows), 500):
                stmt = pg_insert(PortDailyStat).values(rows[i : i + 500])
                if overwrite_backfill:
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["port_id", "stat_date"],
                        set_={c: getattr(stmt.excluded, c) for c in (
                            "berthed_count", "anchored_waiting_count", "avg_wait_hours",
                            "median_wait_hours", "utilization_pct", "data_source")},
                        where=PortDailyStat.data_source == "backfill",
                    )
                else:
                    stmt = stmt.on_conflict_do_nothing(index_elements=["port_id", "stat_date"])
                await session.execute(stmt)
            await session.commit()

    if not dry_run:
        await refresh_coverage(start, end)  # refresh port_stats_source columns
    return {
        "dry_run": dry_run,
        "days_replayed": len(results),
        "rows": len(rows),
        "skipped": skipped,
        "per_day": {d.isoformat(): len(v) for d, v in sorted(results.items())},
    }
