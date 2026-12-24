"""Dark fleet detection engine.

Detects tankers that disable their AIS transponder by monitoring
gaps in AIS transmissions. Normal tankers broadcast every 2-10 seconds
while moving — extended silence indicates potential sanctions evasion.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from sqlalchemy import select, and_, or_, update, delete, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.database import async_session
from app.models import Vessel, AISGap, AISCoverageCell, Port, VesselSchedule
from app.services.mmsi_changes import CHANGED_MMSI, PROBABLY_CHANGED_MMSI, MmsiChanges, NewMmsi
from app.utils.ais_coverage_grid import (
    NEAR_PORT_KM,
    TRACK_LOOKBACK_H,
    CoverageGrid,
    classify_silence,
    track_motion,
)
from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

APP_START_TIME = datetime.now(timezone.utc)

TRACK_BATCH = 500
# Each ship's positions in the TRACK_LOOKBACK_H before it went silent, oldest first.
TRACK_SQL = text(
    """
    SELECT c.mmsi, p.time, p.latitude, p.longitude
    FROM unnest(CAST(:mmsis AS bigint[]), CAST(:ends AS timestamptz[])) AS c(mmsi, ends)
    JOIN LATERAL (
        SELECT time, latitude, longitude
        FROM vessel_positions
        WHERE mmsi = c.mmsi
          AND time BETWEEN c.ends - CAST(:lookback AS interval) AND c.ends
        ORDER BY time
    ) p ON true
    ORDER BY c.mmsi, p.time
    """
)


def _near_any_port(lat, lon, ports: list[tuple[float, float]]) -> bool:
    if lat is None or lon is None:
        return False
    box = NEAR_PORT_KM / 111.0 + 0.05  # cheap prefilter in degrees
    for plat, plon in ports:
        if abs(plat - lat) > box or abs(plon - lon) > box * 3:
            continue
        if haversine_km(lat, lon, plat, plon) <= NEAR_PORT_KM:
            return True
    return False


class DarkFleetDetector:
    """Detects vessels that go dark by analyzing AIS transmission gaps.

    A long silence is only "dark" when we would have expected to hear the ship (see
    app/utils/ais_coverage_grid.py); otherwise the gap is "out_of_coverage".
    A ship heard since under another MMSI is not silent: the gap ends where it was heard again.
    """

    def __init__(self) -> None:
        self._grid: CoverageGrid = CoverageGrid(frozenset())
        self._grid_refreshed_at: float | None = None
        self._mmsi_changes = MmsiChanges()

    async def refresh_coverage(self, session, force: bool = False) -> CoverageGrid:
        """Rebuild the 1-degree coverage grid from recent tanker positions (at most hourly)."""
        now_mono = time.monotonic()
        if (
            not force
            and self._grid_refreshed_at is not None
            and now_mono - self._grid_refreshed_at < settings.AIS_COVERAGE_REFRESH_MINUTES * 60
        ):
            return self._grid
        window_h = int(settings.AIS_COVERAGE_WINDOW_HOURS)
        since = datetime.now(timezone.utc) - timedelta(hours=window_h)
        rows = (
            await session.execute(
                text("""
                    SELECT FLOOR(latitude)::int AS cell_lat,
                           FLOOR(longitude)::int AS cell_lon,
                           COUNT(DISTINCT date_trunc('hour', time))::int AS active_hours,
                           COUNT(DISTINCT mmsi)::int AS vessels
                    FROM vessel_positions
                    WHERE time >= :since
                      AND latitude BETWEEN -90 AND 90
                      AND longitude BETWEEN -180 AND 180
                    GROUP BY 1, 2
                """),
                {"since": since},
            )
        ).all()
        grid = CoverageGrid.from_cells(
            ((r.cell_lat, r.cell_lon, r.active_hours) for r in rows),
            window_hours=window_h,
            min_active_share=settings.AIS_COVERAGE_MIN_ACTIVE_SHARE,
        )
        await session.execute(delete(AISCoverageCell))
        if rows:
            await session.execute(
                pg_insert(AISCoverageCell),
                [
                    {
                        "cell_lat": r.cell_lat,
                        "cell_lon": r.cell_lon,
                        "active_hours": r.active_hours,
                        "window_hours": window_h,
                        "vessels": r.vessels,
                        "covered": (r.cell_lat, r.cell_lon) in grid.covered,
                    }
                    for r in rows
                ],
            )
        self._grid = grid
        self._grid_refreshed_at = now_mono
        logger.info(f"AIS coverage grid: {len(grid.covered)} of {len(rows)} heard 1-degree cells covered")
        return grid

    async def run_periodic(self):
        """Run dark fleet detection every 15 minutes."""
        while True:
            try:
                await self.detect()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Dark fleet detection error: {e}")
            await asyncio.sleep(900)  # 15 minutes

    async def detect(self):
        """Scan all vessels for AIS gaps and update dark fleet status."""
        start_time = time.time()
        stats = {"suspicious": 0, "dark": 0, "extended": 0, "out_of_coverage": 0, "resolved": 0, "changed_mmsi": 0}
        now = datetime.now(timezone.utc)

        async with async_session() as session:
            try:
                grid = await self.refresh_coverage(session)
            except Exception as e:  # without a grid every long silence stays "dark", as before
                logger.warning(f"AIS coverage grid refresh failed: {e}")
                await session.rollback()
                grid = self._grid
            # Get all known commercial tanker vessels
            from app.utils.port_zones import commercial_tanker_filter

            vessels_q = select(Vessel).where(
                and_(
                    Vessel.ship_type.in_(settings.AIS_TANKER_TYPES),
                    commercial_tanker_filter(Vessel),
                    Vessel.last_seen.isnot(None),
                )
            )
            result = await session.execute(vessels_q)
            vessels = result.scalars().all()
            long_silent: list[tuple[Vessel, AISGap | None, float]] = []
            open_gaps = {
                gap.mmsi: gap
                for gap in (await session.execute(select(AISGap).where(AISGap.gap_end.is_(None)))).scalars().all()
            }
            new_mmsis = await self._find_new_mmsis(session, vessels, open_gaps, now)

            for vessel in vessels:
                if vessel.last_seen is None:
                    continue
                    
                seen_before_start = vessel.last_seen < APP_START_TIME

                gap_duration = now - vessel.last_seen
                gap_minutes = gap_duration.total_seconds() / 60
                gap_hours = gap_minutes / 60

                existing_gap = open_gaps.get(vessel.mmsi)
                heard_next = new_mmsis.get(vessel.mmsi)
                if heard_next and heard_next.sure:
                    if existing_gap:
                        await self._end_gap_at_new_mmsi(session, existing_gap, vessel, heard_next)
                        stats["changed_mmsi"] += 1
                    if vessel.operational_state == "dark":  # None once the record is retired
                        vessel.operational_state = "out_of_range"
                    vessel.state_reason = CHANGED_MMSI
                    continue

                # Don't open NEW gaps for vessels last seen before this process started (the
                # silence may be our own downtime), but keep escalating/resolving gaps that are
                # already open so they never freeze in a stale status after a restart/deploy.
                if seen_before_start and existing_gap is None:
                    continue

                if gap_minutes < settings.DARK_FLEET_SUSPICIOUS_MIN:
                    # Normal — if there was an open gap, vessel has reappeared
                    if existing_gap:
                        await self._resolve_gap(session, existing_gap, vessel, now)
                        stats["resolved"] += 1
                elif gap_hours < settings.DARK_FLEET_DARK_HOURS:
                    # Suspicious
                    if not existing_gap:
                        new_gap = AISGap(
                            mmsi=vessel.mmsi,
                            gap_start=vessel.last_seen,
                            last_known_lat=vessel.last_lat,
                            last_known_lon=vessel.last_lon,
                            status="monitoring",
                        )
                        session.add(new_gap)
                        stats["suspicious"] += 1
                        logger.debug(f"AIS gap detected: {vessel.name} (MMSI={vessel.mmsi}), {gap_minutes:.0f} min")
                else:
                    # Silent long enough to matter: judged below, in one batch.
                    long_silent.append((vessel, existing_gap, gap_hours))

            if long_silent:
                await self._judge_long_silences(session, grid, long_silent, stats, new_mmsis)

            await session.commit()

        duration = time.time() - start_time
        if any(stats.values()):
            logger.info(
                f"DarkFleet scan complete in {duration:.1f}s — New: {stats['suspicious']} suspicious, "
                f"{stats['dark']} dark, {stats['extended']} extended, {stats['out_of_coverage']} out of coverage. "
                f"Resolved: {stats['resolved']}, and {stats['changed_mmsi']} heard under another MMSI"
            )
        else:
            logger.info(f"DarkFleet scan complete in {duration:.1f}s — No new events.")

    async def _find_new_mmsis(
        self, session, vessels: list[Vessel], open_gaps: dict[int, AISGap], now: datetime
    ) -> dict[int, NewMmsi]:
        """Asked only for silent records that are, or could now become, dark."""
        silent_since = now - timedelta(minutes=settings.DARK_FLEET_SUSPICIOUS_MIN)
        silent = [
            v
            for v in vessels
            if v.last_seen <= silent_since
            and (v.mmsi in open_gaps or v.last_seen >= APP_START_TIME or v.operational_state == "dark")
        ]
        return await self._mmsi_changes.find(session, silent, now)

    async def _end_gap_at_new_mmsi(self, session, gap: AISGap, vessel: Vessel, heard: NewMmsi) -> None:
        reappeared = SimpleNamespace(
            name=f"{vessel.name} (now MMSI {heard.mmsi})", mmsi=vessel.mmsi, last_lat=heard.lat, last_lon=heard.lon
        )
        await self._resolve_gap(session, gap, reappeared, heard.time)
        gap.silence_reason = CHANGED_MMSI

    async def _judge_long_silences(
        self,
        session,
        grid: CoverageGrid,
        long_silent: list[tuple[Vessel, "AISGap | None", float]],
        stats: dict,
        new_mmsis: dict[int, NewMmsi],
    ) -> None:
        """Dark only if we would have heard it: coverage, port proximity and track motion."""
        ports = [
            (p.latitude, p.longitude)
            for p in (await session.execute(select(Port.latitude, Port.longitude))).all()
            if p.latitude is not None and p.longitude is not None
        ]
        mmsis = [v.mmsi for v, _, _ in long_silent]
        near_destination = {
            r.mmsi
            for r in (
                await session.execute(
                    select(VesselSchedule.mmsi).where(
                        VesselSchedule.mmsi.in_(mmsis),
                        VesselSchedule.remaining_distance_nm.isnot(None),
                        VesselSchedule.remaining_distance_nm <= NEAR_PORT_KM / 1.852,
                    )
                )
            ).all()
        }
        # Track motion is fixed for a gap (the ship is silent), so it is worked out once per gap.
        need_motion = [v for v, gap, _ in long_silent if gap is None or gap.motion_source is None]
        motions = await self._track_motions(session, need_motion)

        for vessel, existing_gap, gap_hours in long_silent:
            if existing_gap is not None and existing_gap.motion_source is not None:
                source = existing_gap.motion_source
                speed, course = existing_gap.motion_speed_kn, existing_gap.motion_course
            elif vessel.mmsi in motions:
                source, (speed, course) = "track", motions[vessel.mmsi]
            elif vessel.last_speed is not None:
                source, speed, course = "reported", vessel.last_speed, vessel.last_course
            else:
                source, speed, course = "none", None, None

            near_port = vessel.mmsi in near_destination or _near_any_port(
                vessel.last_lat, vessel.last_lon, ports
            )
            verdict, reason = classify_silence(
                grid, vessel.last_lat, vessel.last_lon, speed, course, gap_hours, near_port=near_port
            )
            if verdict == "out_of_coverage":
                target, stat_key = "out_of_coverage", "out_of_coverage"
            elif gap_hours < settings.DARK_FLEET_EXTENDED_HOURS:
                target, stat_key = "dark", "dark"
            else:
                target, stat_key = "extended_dark", "extended"

            gap = existing_gap
            if gap is None:
                gap = AISGap(
                    mmsi=vessel.mmsi,
                    gap_start=vessel.last_seen,
                    last_known_lat=vessel.last_lat,
                    last_known_lon=vessel.last_lon,
                    status=target,
                )
                session.add(gap)
                stats[stat_key] += 1
            elif gap.status != target:
                gap.status = target
                stats[stat_key] += 1
                logger.debug(
                    f"AIS gap {target}: {vessel.name} (MMSI={vessel.mmsi}), silent {gap_hours:.1f}h ({reason})"
                )
            gap.silence_reason = PROBABLY_CHANGED_MMSI if vessel.mmsi in new_mmsis else reason
            gap.motion_source = source
            gap.motion_speed_kn = round(speed, 2) if speed is not None else None
            gap.motion_course = round(course, 1) if course is not None else None

    async def _track_motions(self, session, vessels: list[Vessel]) -> dict[int, tuple[float, float]]:
        """(speed_kn, course_deg) from each ship's positions in the hours before it went silent."""
        out: dict[int, tuple[float, float]] = {}
        todo = [v for v in vessels if v.last_seen is not None]
        for i in range(0, len(todo), TRACK_BATCH):
            batch = todo[i : i + TRACK_BATCH]
            rows = (
                await session.execute(
                    TRACK_SQL,
                    {
                        "mmsis": [v.mmsi for v in batch],
                        "ends": [v.last_seen for v in batch],
                        "lookback": timedelta(hours=TRACK_LOOKBACK_H),
                    },
                )
            ).all()
            by_mmsi: dict[int, list] = {}
            for r in rows:
                by_mmsi.setdefault(r.mmsi, []).append((r.time, r.latitude, r.longitude))
            for mmsi, pts in by_mmsi.items():
                m = track_motion(pts)
                if m is not None:
                    out[mmsi] = m
        return out

    async def _resolve_gap(self, session, gap: AISGap, vessel: Vessel, now: datetime):
        """Resolve an AIS gap when the vessel reappears."""
        gap.gap_end = now
        gap.reappear_lat = vessel.last_lat
        gap.reappear_lon = vessel.last_lon
        gap.status = "resolved"

        # Calculate distance jumped
        if (
            gap.last_known_lat is not None
            and gap.last_known_lon is not None
            and vessel.last_lat is not None
            and vessel.last_lon is not None
        ):
            distance = haversine_km(
                gap.last_known_lat, gap.last_known_lon,
                vessel.last_lat, vessel.last_lon,
            )
            gap.distance_jumped_km = round(distance, 2)

            # Check for spoofing — impossible speed
            gap_duration_hours = (now - gap.gap_start).total_seconds() / 3600
            if gap_duration_hours > 0:
                implied_speed_knots = (distance / 1.852) / gap_duration_hours
                if implied_speed_knots > 25:
                    gap.spoofing_suspected = True
                    logger.warning(
                        f"SPOOFING SUSPECTED: {vessel.name} (MMSI={vessel.mmsi}) "
                        f"jumped {distance:.0f}km in {gap_duration_hours:.1f}h "
                        f"= {implied_speed_knots:.0f} knots (impossible)"
                    )

        # Check if reappeared near a port
        if vessel.last_lat and vessel.last_lon:
            ports_q = select(Port)
            ports_result = await session.execute(ports_q)
            ports = ports_result.scalars().all()

            for port in ports:
                dist = haversine_km(
                    vessel.last_lat, vessel.last_lon,
                    port.latitude, port.longitude,
                )
                if dist < 10:
                    gap.near_port_on_reappear = port.name
                    logger.info(
                        f"COVERT PORT VISIT: {vessel.name} reappeared near {port.name}"
                    )
                    break

        logger.debug(
            f"AIS gap resolved: {vessel.name} (MMSI={vessel.mmsi}), "
            f"distance_jumped={gap.distance_jumped_km}km"
        )
