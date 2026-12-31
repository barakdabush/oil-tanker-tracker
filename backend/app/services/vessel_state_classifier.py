"""Vessel operational state classifier and interval history recorder.

Periodically classifies every recently-seen tanker into a single mutually-exclusive
operational state (dark, sts_transfer, at_port, anchored_waiting, floating_storage,
in_transit_laden, in_transit_ballast, idle_drifting), records state-transition
intervals in `vessel_state_history`, and rolls up daily port congestion metrics
into `port_daily_stats`.
"""

import asyncio
import logging
import math
import statistics
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, desc, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import async_session
from app.models import (
    AISGap,
    CargoEvent,
    Port,
    PortDailyStat,
    STSEvent,
    UnlocodePort,
    Vessel,
    VesselPosition,
    VesselSchedule,
    VesselStateHistory,
)
from app.services.floating_storage import can_store_oil, is_storage_place
from app.services.state_intervals import load_lying_since
from app.services.vessel_writer import run_with_deadlock_retry
from app.services.mmsi_changes import CHANGED_MMSI
from app.utils.geo import haversine_km
from app.utils.port_calls import BERTHED_STATE, IN_PORT_STATES, LYING_AT_SEA_STATES, StateInterval
from app.utils.port_clock import CLOCKED_STATES, FLOATING_STORAGE_AFTER
from app.utils.port_zones import (
    is_small_barge_or_harbor_craft,
    parse_geojson_zone,
    point_in_zone,
)

logger = logging.getLogger(__name__)

CLASSIFY_INTERVAL_SECONDS = 5 * 60  # 5 minutes
DARK_AGE_HOURS = 6.0
AT_PORT_RADIUS_KM = 5.0
KINEMATIC_BERTH_MAX_PORT_KM = 8.0
ANCHORAGE_RADIUS_KM = 25.0
ANCHOR_NAV_MAX_PORT_KM = 40.0
NAMED_PORT_MAX_KM = 100.0  # A port further away is the next voyage, or an old destination

# Stationary berth-vs-anchorage kinematics (3h lookback window)
KINEMATICS_WINDOW_HOURS = 3.0
KINEMATICS_MIN_SAMPLES = 3
LOCKED_BERTH_MIN_SPAN_HOURS = 1.0
LOCKED_BERTH_MAX_DRIFT_M = 55.0
LOCKED_BERTH_MAX_HEADING_SPREAD_DEG = 15.0
ANCHOR_SWING_MIN_SPAN_HOURS = 0.75
ANCHOR_SWING_MIN_DRIFT_M = 80.0
ANCHOR_SWING_MIN_HEADING_SPREAD_DEG = 35.0
STOPPED_MAX_DRIFT_M = 1000.0  # The largest tankers swing within about 500 m of their mean position


@dataclass(frozen=True)
class StationaryKinematics:
    """Short-window position drift & heading stability metrics for berth vs. anchorage detection."""

    sample_count: int
    span_hours: float
    max_drift_m: float
    heading_spread_deg: Optional[float]
    is_locked_berth: bool
    is_anchor_swing: bool


def _circular_arc_spread_deg(angles_deg: list[float]) -> Optional[float]:
    """Return minimum angular arc (0..360 deg) containing all compass headings."""
    if len(angles_deg) < 2:
        return None
    normalized = sorted(a % 360.0 for a in angles_deg)
    max_gap = 0.0
    for i in range(len(normalized) - 1):
        gap = normalized[i + 1] - normalized[i]
        if gap > max_gap:
            max_gap = gap
    wrap_gap = (normalized[0] + 360.0) - normalized[-1]
    if wrap_gap > max_gap:
        max_gap = wrap_gap
    return round(max(0.0, 360.0 - max_gap), 1)


def compute_stationary_kinematics(
    samples: list[tuple[float, float, float, Optional[float]]],
) -> Optional[StationaryKinematics]:
    """Compute drift & heading spread from `[(epoch_sec, lat, lon, heading_or_course_deg), ...]`."""
    if len(samples) < KINEMATICS_MIN_SAMPLES:
        return None

    times = [s[0] for s in samples]
    span_hours = (max(times) - min(times)) / 3600.0
    mean_lat = sum(s[1] for s in samples) / len(samples)
    mean_lon = sum(s[2] for s in samples) / len(samples)

    max_drift_m = max(
        haversine_km(mean_lat, mean_lon, s[1], s[2]) * 1000.0 for s in samples
    )
    valid_headings = [
        float(s[3])
        for s in samples
        if s[3] is not None and 0.0 <= float(s[3]) < 360.0
    ]
    heading_spread = _circular_arc_spread_deg(valid_headings)

    is_locked = (
        span_hours >= LOCKED_BERTH_MIN_SPAN_HOURS
        and max_drift_m <= LOCKED_BERTH_MAX_DRIFT_M
        and (heading_spread is None or heading_spread <= LOCKED_BERTH_MAX_HEADING_SPREAD_DEG)
    )
    is_swing = span_hours >= ANCHOR_SWING_MIN_SPAN_HOURS and (
        max_drift_m >= ANCHOR_SWING_MIN_DRIFT_M
        or (heading_spread is not None and heading_spread >= ANCHOR_SWING_MIN_HEADING_SPREAD_DEG)
    )

    return StationaryKinematics(
        sample_count=len(samples),
        span_hours=round(span_hours, 2),
        max_drift_m=round(max_drift_m, 1),
        heading_spread_deg=heading_spread,
        is_locked_berth=is_locked,
        is_anchor_swing=is_swing,
    )


from app.utils.cargo import (
    estimate_dwt_from_dimensions,
    get_class_laden_ballast_thresholds,
    is_draft_physically_valid,
)


def determine_cargo_status(
    draft: Optional[float],
    min_draft: Optional[float],
    max_draft: Optional[float],
    latest_cargo_event_type: Optional[str] = None,
    length_m: Optional[float] = None,
) -> str:
    """Infer whether a tanker is laden or ballast from per-vessel draft bounds, cargo events, or hull-class draft benchmarks."""
    valid_draft = is_draft_physically_valid(draft, length_m=length_m)
    if (
        valid_draft
        and draft is not None
        and min_draft is not None
        and max_draft is not None
        and is_draft_physically_valid(min_draft, length_m=length_m)
        and is_draft_physically_valid(max_draft, length_m=length_m)
        and (max_draft - min_draft) >= 0.8
    ):
        ratio = (draft - min_draft) / (max_draft - min_draft)
        if ratio >= 0.6:
            return "laden"
        if ratio <= 0.4:
            return "ballast"

    if latest_cargo_event_type == "loading":
        return "laden"
    if latest_cargo_event_type == "unloading":
        return "ballast"

    if valid_draft and draft is not None and length_m is not None:
        thresholds = get_class_laden_ballast_thresholds(length_m)
        if thresholds is not None:
            ballast_max, laden_min = thresholds
            if draft >= laden_min:
                return "laden"
            if draft <= ballast_max:
                return "ballast"

    return "unknown"


def _seems_stopped(
    nav_status: Optional[int], kinematics: Optional[StationaryKinematics], in_port_zone: bool
) -> bool:
    """Whether a ship that sends no speed lies still, judged by where it was and what it says it does."""
    if kinematics is not None:
        return kinematics.max_drift_m <= STOPPED_MAX_DRIFT_M
    return nav_status in (1, 5) or in_port_zone


def classify_vessel_state_with_reason(
    *,
    age_hours: float,
    speed: Optional[float],
    nav_status: Optional[int],
    cargo_status: str,
    is_dark: bool,
    in_active_sts: bool,
    nearest_port_id: Optional[int],
    nearest_port_dist_km: Optional[float],
    stationary_days: float = 0.0,
    berth_zone_port_id: Optional[int] = None,
    anchorage_zone_port_id: Optional[int] = None,
    is_small_craft: bool = False,
    kinematics: Optional[StationaryKinematics] = None,
    out_of_coverage: bool = False,
    near_named_port_id: Optional[int] = None,
) -> tuple[str, Optional[int], str]:
    """Return `(operational_state, current_port_id, state_reason)` using mutually-exclusive priority rules.

    `state_reason` records the exact condition that triggered the state so operators can
    audit classifications and surface AIS-vs-kinematics anomalies.
    """
    if is_dark:
        return "dark", None, "dark_gap_open"
    if age_hours > DARK_AGE_HOURS:
        if out_of_coverage:
            # Silent, but outside where our feeds hear ships: not evidence of AIS being off.
            return "out_of_range", None, "out_of_coverage"
        return "dark", None, "ais_stale_over_6h"

    if in_active_sts:
        return "sts_transfer", None, "active_sts_encounter"

    if speed is None and not _seems_stopped(
        nav_status, kinematics, berth_zone_port_id is not None or anchorage_zone_port_id is not None
    ):
        states = {"laden": "in_transit_laden", "ballast": "in_transit_ballast"}
        return states.get(cargo_status, "in_transit_unknown"), None, "speed_unknown"
    spd = speed if speed is not None else 0.0
    is_locked = bool(kinematics and kinematics.is_locked_berth)
    is_swing = bool(kinematics and kinematics.is_anchor_swing)

    if not is_small_craft:
        # 3a. Berthed / moored inside an explicit PostGIS berth polygon
        if berth_zone_port_id is not None and (nav_status == 5 or spd <= 0.5):
            if nav_status == 5 and is_swing:
                return "at_port", berth_zone_port_id, "nav_moored_swing_anomaly"
            if nav_status == 5:
                return "at_port", berth_zone_port_id, "berth_polygon_moored"
            if is_locked:
                return "at_port", berth_zone_port_id, "berth_polygon_locked"
            return "at_port", berth_zone_port_id, "berth_polygon_stationary"

        # 3b. Point-distance + kinematic fallback for ports without polygons yet
        if (
            berth_zone_port_id is None
            and anchorage_zone_port_id is None
            and nearest_port_id is not None
            and nearest_port_dist_km is not None
        ):
            if nearest_port_dist_km <= AT_PORT_RADIUS_KM and (nav_status == 5 or spd <= 0.5):
                if nav_status == 5:
                    reason = "nav_moored_swing_anomaly" if is_swing else "nav_moored"
                    return "at_port", nearest_port_id, reason
                if nav_status == 1:
                    # AIS explicitly says At Anchor inside 5km — keep anchored_waiting & flag if locked tight
                    reason = "nav_anchored_locked_anomaly" if is_locked else "nav_anchored"
                    return "anchored_waiting", nearest_port_id, reason
                if is_swing:
                    # Swinging on anchor chain within 5km of port center -> queue wait, not berth
                    return "anchored_waiting", nearest_port_id, "kinematic_anchor_swing"
                if is_locked:
                    return "at_port", nearest_port_id, "kinematic_locked_berth"
                return "at_port", nearest_port_id, "port_radius_stationary"

            if (
                AT_PORT_RADIUS_KM < nearest_port_dist_km <= KINEMATIC_BERTH_MAX_PORT_KM
                and spd <= 0.5
                and nav_status != 1
                and (nav_status == 5 or is_locked)
            ):
                if nav_status == 5:
                    reason = "nav_moored_swing_anomaly" if is_swing else "nav_moored_near_port"
                    return "at_port", nearest_port_id, reason
                return "at_port", nearest_port_id, "kinematic_locked_berth"

        # 4a. Anchored waiting inside an explicit PostGIS anchorage (or maneuvering slowly in berth zone)
        if spd <= 1.5 and anchorage_zone_port_id is not None:
            # Ships also wait in the anchorage of a neighbour, so the port that the ship itself names goes first
            waits_for = near_named_port_id if near_named_port_id is not None else anchorage_zone_port_id
            if is_swing:
                return "anchored_waiting", waits_for, "anchorage_polygon_swing"
            if is_locked:
                return "anchored_waiting", waits_for, "anchorage_polygon_locked_anomaly"
            return "anchored_waiting", waits_for, "anchorage_polygon"

        if spd <= 1.5 and berth_zone_port_id is not None:
            return "anchored_waiting", berth_zone_port_id, "berth_zone_maneuvering"

        # 4b. Point-distance fallback for ports without polygons yet
        if (
            berth_zone_port_id is None
            and anchorage_zone_port_id is None
            and nearest_port_id is not None
            and nearest_port_dist_km is not None
            and spd <= 1.5
        ):
            if nearest_port_dist_km <= ANCHORAGE_RADIUS_KM or (
                nav_status == 1 and nearest_port_dist_km <= ANCHOR_NAV_MAX_PORT_KM
            ):
                if nav_status == 1 and is_locked:
                    return "anchored_waiting", nearest_port_id, "nav_anchored_locked_anomaly"
                if is_swing:
                    return "anchored_waiting", nearest_port_id, "kinematic_anchor_swing"
                if nav_status == 1:
                    return "anchored_waiting", nearest_port_id, "nav_anchored"
                return "anchored_waiting", nearest_port_id, "anchorage_radius_slow"

    # 5. Floating storage (laden, stationary offshore >= 7 days)
    if (
        spd <= 1.5
        and berth_zone_port_id is None
        and anchorage_zone_port_id is None
        and (nearest_port_dist_km is None or nearest_port_dist_km > ANCHORAGE_RADIUS_KM)
        and cargo_status == "laden"
        and stationary_days >= FLOATING_STORAGE_AFTER / timedelta(days=1)
    ):
        return "floating_storage", None, "offshore_laden_7d_plus"

    # 6 & 7. Underway in transit
    if spd > 3.0 or (nav_status == 0 and spd > 1.5):
        if cargo_status == "laden":
            return "in_transit_laden", None, "underway_laden"
        if cargo_status == "ballast":
            return "in_transit_ballast", None, "underway_ballast"
        return "in_transit_unknown", None, "underway_cargo_unknown"

    # 8. Idle / drifting offshore
    return "idle_drifting", None, "offshore_low_speed"


def classify_vessel_state(
    *,
    age_hours: float,
    speed: Optional[float],
    nav_status: Optional[int],
    cargo_status: str,
    is_dark: bool,
    in_active_sts: bool,
    nearest_port_id: Optional[int],
    nearest_port_dist_km: Optional[float],
    stationary_days: float = 0.0,
    berth_zone_port_id: Optional[int] = None,
    anchorage_zone_port_id: Optional[int] = None,
    is_small_craft: bool = False,
    kinematics: Optional[StationaryKinematics] = None,
) -> tuple[str, Optional[int]]:
    """Return `(operational_state, current_port_id)` (backward-compatible wrapper)."""
    state, port_id, _ = classify_vessel_state_with_reason(
        age_hours=age_hours,
        speed=speed,
        nav_status=nav_status,
        cargo_status=cargo_status,
        is_dark=is_dark,
        in_active_sts=in_active_sts,
        nearest_port_id=nearest_port_id,
        nearest_port_dist_km=nearest_port_dist_km,
        stationary_days=stationary_days,
        berth_zone_port_id=berth_zone_port_id,
        anchorage_zone_port_id=anchorage_zone_port_id,
        is_small_craft=is_small_craft,
        kinematics=kinematics,
    )
    return state, port_id


class VesselStateClassifier:
    """Classifies active tankers into operational states and logs transitions."""

    def __init__(self) -> None:
        self._clocks_checked = False  # After a start, the clocks of all ships that lie still are worked out once

    async def run_periodic(self):
        """Run vessel state classification every 5 minutes."""
        await asyncio.sleep(20)
        while True:
            try:
                await self.classify_all()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Vessel state classification error: {e}")
            await asyncio.sleep(CLASSIFY_INTERVAL_SECONDS)

    async def classify_all(self) -> dict[str, int]:
        """Classify all recently-seen vessels and update port daily stats."""
        start_time = time.time()
        now = datetime.now(timezone.utc)
        recency_cutoff = now - timedelta(hours=48)

        async def _classify_once() -> tuple[int, int, int]:
            transitions = 0
            port_live_counts: dict[int, dict[str, list[float]]] = {}

            async with async_session() as session:
                # 1. Load ports + optional PostGIS berth/anchorage polygons in deterministic ID order
                raw_ports = (
                    await session.execute(
                        select(
                            Port.id,
                            Port.latitude,
                            Port.longitude,
                            func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
                            func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
                        ).order_by(Port.id.asc())
                    )
                ).all()

                polygon_ports = []
                radius_ports = []
                for row in raw_ports:
                    pid, plat, plon = row[0], row[1], row[2]
                    berth_zone = parse_geojson_zone(row[3]) if len(row) > 3 and row[3] else None
                    anch_zone = parse_geojson_zone(row[4]) if len(row) > 4 and row[4] else None
                    if berth_zone is not None or anch_zone is not None:
                        polygon_ports.append((pid, berth_zone, anch_zone))
                    else:
                        radius_ports.append((pid, plat, plon))

                # 2. Load recently seen vessels in ascending MMSI order so row
                # locks are acquired in the same order as AIS ingestion upserts
                vessels = (
                    await session.execute(
                        select(Vessel)
                        .where(
                            Vessel.last_seen >= recency_cutoff,
                            Vessel.last_lat.isnot(None),
                            Vessel.last_lon.isnot(None),
                        )
                        .order_by(Vessel.mmsi.asc())
                    )
                ).scalars().all()

                if not vessels:
                    return 0, 0, 0

                mmsis = [v.mmsi for v in vessels]

                # 3. Open AIS gaps: dark (silent where we'd hear it) vs out of coverage
                gap_rows = (
                    await session.execute(
                        select(AISGap.mmsi, AISGap.status, AISGap.silence_reason).where(
                            AISGap.mmsi.in_(mmsis),
                            AISGap.gap_end.is_(None),
                            AISGap.status.in_(["dark", "extended_dark", "out_of_coverage"]),
                        )
                    )
                ).all()
                dark_mmsis = {r.mmsi for r in gap_rows if r.status != "out_of_coverage"}
                out_of_coverage_mmsis = {r.mmsi for r in gap_rows if r.status == "out_of_coverage"}
                # why the silence was judged dark / out of coverage (stored by DarkFleetDetector)
                silence_reason_by_mmsi = {
                    r.mmsi: getattr(r, "silence_reason", None)
                    for r in gap_rows
                    if getattr(r, "silence_reason", None)
                }

                # 4. Active STS encounters in the last 6h
                sts_cutoff = now - timedelta(hours=6)
                sts_rows = (
                    await session.execute(
                        select(STSEvent.vessel_a_mmsi, STSEvent.vessel_b_mmsi).where(
                            and_(
                                STSEvent.start_time >= sts_cutoff,
                                STSEvent.end_time.is_(None),
                            )
                        )
                    )
                ).all()
                sts_mmsis = {
                    m for row in sts_rows for m in (row.vessel_a_mmsi, row.vessel_b_mmsi)
                }

                # 5. Latest nav_status per MMSI (last 6h)
                nav_rows = (
                    await session.execute(
                        text("""
                            SELECT DISTINCT ON (mmsi) mmsi, nav_status
                            FROM vessel_positions
                            WHERE time >= :cutoff AND nav_status IS NOT NULL
                            ORDER BY mmsi, time DESC
                        """),
                        {"cutoff": now - timedelta(hours=6)},
                    )
                ).all()
                nav_by_mmsi = {r.mmsi: r.nav_status for r in nav_rows}

                # 6. Latest cargo event per MMSI (last 30d)
                cargo_rows = (
                    await session.execute(
                        text("""
                            SELECT DISTINCT ON (mmsi) mmsi, event_type
                            FROM cargo_events
                            WHERE created_at >= :cutoff
                            ORDER BY mmsi, created_at DESC
                        """),
                        {"cutoff": now - timedelta(days=30)},
                    )
                ).all()
                cargo_by_mmsi = {r.mmsi: r.event_type for r in cargo_rows}

                # 7. Prefetch all open state history intervals in a single query
                # before mutating Vessel objects so SQLAlchemy never autoflushes
                # partial UPDATEs mid-loop and holds locks during SELECTs.
                open_history_rows = (
                    await session.execute(
                        select(VesselStateHistory).where(
                            VesselStateHistory.mmsi.in_(mmsis),
                            VesselStateHistory.ended_at.is_(None),
                        )
                    )
                ).scalars().all()
                open_history_by_mmsi: dict[int, list[VesselStateHistory]] = {}
                for row in open_history_rows:
                    open_history_by_mmsi.setdefault(row.mmsi, []).append(row)

                # 7b. Prefetch 3h position & heading samples for slow vessels (<= 1.5 kn)
                # in a single batch query to compute locked-berth vs. anchor-swing kinematics.
                slow_mmsis = [
                    v.mmsi
                    for v in vessels
                    if (v.last_speed is None or v.last_speed <= 1.5)
                    and (v.last_seen is not None and (now - v.last_seen).total_seconds() <= DARK_AGE_HOURS * 3600.0)
                ]
                kinematics_by_mmsi: dict[int, StationaryKinematics] = {}
                if slow_mmsis:
                    kin_cutoff = now - timedelta(hours=KINEMATICS_WINDOW_HOURS)
                    kin_rows = (
                        await session.execute(
                            select(
                                VesselPosition.mmsi,
                                VesselPosition.time,
                                VesselPosition.latitude,
                                VesselPosition.longitude,
                                VesselPosition.heading,
                                VesselPosition.course,
                            ).where(
                                VesselPosition.mmsi.in_(slow_mmsis),
                                VesselPosition.time >= kin_cutoff,
                            )
                        )
                    ).all()
                    samples_by_mmsi: dict[int, list[tuple[float, float, float, Optional[float]]]] = {}
                    for r in kin_rows:
                        ts = r.time.timestamp() if r.time else 0.0
                        hdg = (
                            float(r.heading)
                            if (r.heading is not None and 0.0 <= float(r.heading) < 360.0)
                            else (
                                float(r.course)
                                if (r.course is not None and 0.0 <= float(r.course) < 360.0)
                                else None
                            )
                        )
                        samples_by_mmsi.setdefault(r.mmsi, []).append(
                            (ts, float(r.latitude), float(r.longitude), hdg)
                        )
                    for m, samples in samples_by_mmsi.items():
                        kin = compute_stationary_kinematics(samples)
                        if kin is not None:
                            kinematics_by_mmsi[m] = kin

                # 7c. The port that each ship reports as its destination
                named_ports = dict(
                    (
                        await session.execute(
                            select(VesselSchedule.mmsi, UnlocodePort.oil_port_id)
                            .join(UnlocodePort, UnlocodePort.locode == VesselSchedule.resolved_locode)
                            .where(VesselSchedule.mmsi.in_(mmsis), UnlocodePort.oil_port_id.isnot(None))
                        )
                    ).tuples().all()
                )
                port_places = {row[0]: (row[1], row[2]) for row in raw_ports}
                stays: dict[int, StateInterval] = {}  # Of the ships whose clock must be set

                # 8. Classify each vessel in memory (no DB round-trips inside loop)
                for v in vessels:
                    v_length = getattr(v, "length", None)
                    v_beam = getattr(v, "beam", None)

                    # Self-heal missing DWT from AIS length × beam (never overwrites explicit DWT)
                    if (getattr(v, "dwt", None) is None or (getattr(v, "dwt", 0) or 0) <= 0) and v_length:
                        est_dwt = estimate_dwt_from_dimensions(v_length, v_beam)
                        if est_dwt is not None:
                            v.dwt = est_dwt

                    # Self-heal corrupted drafts (e.g., 10x-divided 1.91m VLCC glitches or 25.5m sentinels)
                    if v.draft is not None and not is_draft_physically_valid(v.draft, length_m=v_length):
                        v.draft = None
                    if v.min_draft is not None and not is_draft_physically_valid(v.min_draft, length_m=v_length):
                        v.min_draft = None
                    if v.max_draft is not None and not is_draft_physically_valid(v.max_draft, length_m=v_length):
                        v.max_draft = None

                    # Update observed draft bounds only from physically valid drafts
                    if v.draft is not None and is_draft_physically_valid(v.draft, length_m=v_length):
                        if v.min_draft is None or v.draft < v.min_draft:
                            v.min_draft = v.draft
                        if v.max_draft is None or v.draft > v.max_draft:
                            v.max_draft = v.draft

                    cargo_status = determine_cargo_status(
                        v.draft,
                        v.min_draft,
                        v.max_draft,
                        cargo_by_mmsi.get(v.mmsi),
                        length_m=v_length,
                    )
                    v.cargo_status = cargo_status

                    # Match explicit PostGIS berth / anchorage polygons first
                    berth_zone_port_id = None
                    anchorage_zone_port_id = None
                    for pid, berth_zone, anch_zone in polygon_ports:
                        if berth_zone is not None and point_in_zone(v.last_lon, v.last_lat, berth_zone):
                            berth_zone_port_id = pid
                            break
                        if anchorage_zone_port_id is None and anch_zone is not None and point_in_zone(v.last_lon, v.last_lat, anch_zone):
                            anchorage_zone_port_id = pid

                    # Point-distance fallback ONLY for ports that do not have polygons yet
                    nearest_port_id = None
                    nearest_dist_km = None
                    if berth_zone_port_id is None and anchorage_zone_port_id is None:
                        for pid, plat, plon in radius_ports:
                            if abs(v.last_lat - plat) > 0.45:
                                continue
                            lon_margin = 0.45 / max(0.2, math.cos(math.radians(plat)))
                            if abs(v.last_lon - plon) > lon_margin:
                                continue
                            d_km = haversine_km(v.last_lat, v.last_lon, plat, plon)
                            if nearest_dist_km is None or d_km < nearest_dist_km:
                                nearest_dist_km = d_km
                                nearest_port_id = pid

                    age_hours = (now - v.last_seen).total_seconds() / 3600.0 if v.last_seen else 999.0
                    stationary_days = 0.0  # Only of ships that can be floating storage
                    if (
                        v.operational_state in LYING_AT_SEA_STATES
                        and v.state_since
                        and can_store_oil(v)
                        and is_storage_place(v.last_lat, v.last_lon)
                    ):
                        stationary_days = (now - v.state_since).total_seconds() / 86400.0

                    small_craft = is_small_barge_or_harbor_craft(
                        getattr(v, "length", None),
                        getattr(v, "dwt", None),
                        getattr(v, "beam", None),
                    )

                    # Set by DarkFleetDetector: this record is silent because the ship uses another MMSI
                    changed_mmsi = getattr(v, "state_reason", None) == CHANGED_MMSI and age_hours > DARK_AGE_HOURS
                    named_port_id = named_ports.get(v.mmsi)
                    named_port_is_near = named_port_id in port_places and (
                        haversine_km(v.last_lat, v.last_lon, *port_places[named_port_id]) <= NAMED_PORT_MAX_KM
                    )
                    new_state, new_port_id, new_reason = classify_vessel_state_with_reason(
                        age_hours=age_hours,
                        speed=v.last_speed,
                        nav_status=nav_by_mmsi.get(v.mmsi),
                        cargo_status=cargo_status,
                        is_dark=(v.mmsi in dark_mmsis and age_hours >= DARK_AGE_HOURS and not changed_mmsi),
                        out_of_coverage=v.mmsi in out_of_coverage_mmsis or changed_mmsi,
                        in_active_sts=v.mmsi in sts_mmsis,
                        nearest_port_id=nearest_port_id,
                        nearest_port_dist_km=nearest_dist_km,
                        stationary_days=stationary_days,
                        berth_zone_port_id=berth_zone_port_id,
                        anchorage_zone_port_id=anchorage_zone_port_id,
                        is_small_craft=small_craft,
                        kinematics=kinematics_by_mmsi.get(v.mmsi),
                        near_named_port_id=named_port_id if named_port_is_near else None,
                    )
                    if new_state in ("dark", "out_of_range") and v.mmsi in silence_reason_by_mmsi:
                        new_reason = silence_reason_by_mmsi[v.mmsi]
                    if changed_mmsi:
                        new_reason = CHANGED_MMSI

                    if getattr(v, "state_reason", None) != new_reason:
                        v.state_reason = new_reason

                    if new_state != v.operational_state or new_port_id != v.current_port_id:
                        # Close open interval in vessel_state_history
                        for open_row in open_history_by_mmsi.get(v.mmsi, ()):
                            open_row.ended_at = now
                            open_row.duration_hours = round(
                                max(0.0, (now - open_row.started_at).total_seconds() / 3600.0), 2
                            )

                        # Open new interval
                        session.add(
                            VesselStateHistory(
                                mmsi=v.mmsi,
                                state=new_state,
                                cargo_status=cargo_status,
                                port_id=new_port_id,
                                started_at=now,
                                ended_at=None,
                                duration_hours=None,
                                start_lat=v.last_lat,
                                start_lon=v.last_lon,
                            )
                        )
                        v.operational_state = new_state
                        v.state_since = now
                        v.current_port_id = new_port_id
                        transitions += 1
                        if new_state in CLOCKED_STATES:
                            stays[v.mmsi] = StateInterval(new_state, new_port_id, now, None, v.last_lat, v.last_lon)
                    elif not self._clocks_checked and new_state in CLOCKED_STATES and v.mmsi in open_history_by_mmsi:
                        row = max(open_history_by_mmsi[v.mmsi], key=lambda r: r.started_at)
                        stays[v.mmsi] = StateInterval(new_state, new_port_id, row.started_at, None, row.start_lat, row.start_lon)

                # 8b. The clocks of the ships that came to lie in a port or still at sea, and once after a start those of all of them
                if stays:
                    with session.no_autoflush:
                        clocks = await load_lying_since(session, stays)
                    for v in vessels:
                        if v.mmsi in clocks and v.state_since != clocks[v.mmsi]:
                            v.state_since = clocks[v.mmsi]

                # 8c. Live port congestion stats
                for v in vessels:
                    is_latest = getattr(v, "superseded_by_mmsi", None) is None
                    if is_latest and v.current_port_id is not None and v.operational_state in IN_PORT_STATES:
                        bucket = port_live_counts.setdefault(
                            v.current_port_id, {"berthed": [], "anchored": []}
                        )
                        wait_h = (
                            max(0.0, (now - v.state_since).total_seconds() / 3600.0)
                            if v.state_since
                            else 0.0
                        )
                        if v.operational_state == BERTHED_STATE:
                            bucket["berthed"].append(wait_h)
                        else:
                            bucket["anchored"].append(wait_h)

                # 9. Upsert today's port_daily_stats (with no_autoflush on the
                # read so Vessel UPDATEs flush together right before commit)
                today = now.date()
                if port_live_counts:
                    with session.no_autoflush:
                        peak_rows = (
                            await session.execute(
                                select(
                                    PortDailyStat.port_id,
                                    func.max(
                                        PortDailyStat.berthed_count
                                        + PortDailyStat.anchored_waiting_count
                                    ).label("peak"),
                                )
                                .where(PortDailyStat.stat_date >= today - timedelta(days=90))
                                .group_by(PortDailyStat.port_id)
                            )
                        ).all()
                    peaks = {r.port_id: int(r.peak or 0) for r in peak_rows}

                    for pid, counts in sorted(port_live_counts.items()):
                        berthed = len(counts["berthed"])
                        anchored = len(counts["anchored"])
                        total_at_port = berthed + anchored
                        peak = max(peaks.get(pid, 0), total_at_port, 1)
                        util_pct = round(min(100.0, (total_at_port / peak) * 100.0), 1)
                        avg_wait = (
                            round(sum(counts["anchored"]) / anchored, 2) if anchored > 0 else None
                        )
                        active_waits = [w for w in counts["anchored"] if w < 168.0]
                        median_source = active_waits if active_waits else counts["anchored"]
                        median_wait = (
                            round(float(statistics.median(median_source)), 2)
                            if median_source
                            else None
                        )

                        stmt = pg_insert(PortDailyStat).values(
                            port_id=pid,
                            stat_date=today,
                            berthed_count=berthed,
                            anchored_waiting_count=anchored,
                            avg_wait_hours=avg_wait,
                            median_wait_hours=median_wait,
                            utilization_pct=util_pct,
                            updated_at=now,
                        )
                        stmt = stmt.on_conflict_do_update(
                            index_elements=["port_id", "stat_date"],
                            set_={
                                "berthed_count": stmt.excluded.berthed_count,
                                "anchored_waiting_count": stmt.excluded.anchored_waiting_count,
                                "avg_wait_hours": stmt.excluded.avg_wait_hours,
                                "median_wait_hours": stmt.excluded.median_wait_hours,
                                "utilization_pct": stmt.excluded.utilization_pct,
                                "updated_at": stmt.excluded.updated_at,
                            },
                        )
                        await session.execute(stmt)

                    # Zero out any port that had vessels earlier today but is now empty
                    # so stale utilization_pct does not linger on empty ports.
                    active_pids = list(port_live_counts.keys())
                    await session.execute(
                        update(PortDailyStat)
                        .where(
                            PortDailyStat.stat_date == today,
                            PortDailyStat.port_id.notin_(active_pids),
                            (PortDailyStat.berthed_count > 0)
                            | (PortDailyStat.anchored_waiting_count > 0)
                            | (PortDailyStat.utilization_pct > 0),
                        )
                        .values(
                            berthed_count=0,
                            anchored_waiting_count=0,
                            avg_wait_hours=None,
                            median_wait_hours=None,
                            utilization_pct=0.0,
                            updated_at=now,
                        )
                    )

                await session.commit()

            return len(vessels), transitions, len(port_live_counts)

        classified, transitions, ports_touched = await run_with_deadlock_retry(
            _classify_once,
            label="vessel_state_classifier.classify_all",
        )
        self._clocks_checked = True

        elapsed = round(time.time() - start_time, 2)
        if transitions > 0:
            logger.info(
                f"VesselStateClassifier: classified {classified} vessels, "
                f"{transitions} transitions across {ports_touched} ports in {elapsed}s"
            )
        return {"classified": classified, "transitions": transitions}
