"""Periodic global vessel schedule, ETA delay, and sea-route evaluator.

Runs in ``worker.py`` every 5 minutes to:
1. Ensure ``unlocode_ports`` is seeded from the bundled dataset.
2. Resolve raw AIS ``destination`` strings for recently active vessels.
3. Compute/refresh maritime sea routes (via ``searoute``) only when a vessel
   changes destination or moves > 5 nm since its last routed position.
4. Classify schedule status (``on_time``, ``slight_delay``, ``delayed``,
   ``overdue``, ``stale_eta``, ``arrived``, ``for_orders``, ``unmapped``).
5. Track ETA slippage ("ETA creep") and completed voyage arrivals in
   ``vessel_schedule_history``.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.schedule import UnlocodePort, VesselSchedule, VesselScheduleHistory
from app.models.vessel import Vessel
from app.services.destination_resolver import (
    DestinationResolver,
    PortRecord,
    ensure_unlocode_ports_seeded,
    get_destination_resolver,
)
from app.services.sea_router import KM_PER_NM, SeaRouteResult, compute_sea_route
from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

EVALUATE_INTERVAL_SECONDS = 5 * 60  # 5 minutes
ACTIVE_WINDOW_HOURS = 24
REROUTE_MIN_MOVE_NM = 5.0
ARRIVED_RADIUS_KM = 30.0
DEFAULT_CRUISING_SPEED_KNOTS = 12.0
MIN_ASSUMED_SPEED_KNOTS = 6.0
MAX_ASSUMED_SPEED_KNOTS = 18.0

ON_TIME_TOLERANCE_HOURS = 6.0
SLIGHT_DELAY_MAX_HOURS = 24.0
STALE_ETA_PAST_HOURS = 72.0
STALE_ETA_MAX_PAST_HOURS = 14 * 24.0  # Unconditional stale cutoff (14 days past ETA)
STALE_ETA_MIN_DIST_NM = 300.0
STALE_ETA_FAR_PAST_DIST_NM = 1500.0  # Past ETA while still >1500 nm away -> stale previous-leg ETA
STALE_ETA_UNREFRESHED_HOURS = 5 * 24.0  # Past ETA not refreshed by AIS Type 5 in >5 days -> stale
STALE_ETA_NO_ETA_SOURCE_PAST_HOURS = 48.0  # Non-ETA feeds (e.g. hormuz_now) with >48h past ETA & no eta_updated_at
MAX_PLAUSIBLE_SLIPPAGE_HOURS = 21 * 24.0   # >21d ETA jump indicates a repeat/new voyage, not single-voyage creep
STALE_ORIGINAL_ETA_PAST_HOURS = 14 * 24.0  # Reset original_eta if prior voyage baseline is >14d in the past
ETA_SLIPPAGE_LOG_THRESHOLD_HOURS = 2.0
EVAL_CHUNK_SIZE = 150


@dataclass(frozen=True)
class EvaluationResult:
    resolved_locode: Optional[str]
    resolved_port: Optional[PortRecord]
    match_method: str
    match_confidence: float
    reported_eta: Optional[datetime]
    original_eta: Optional[datetime]
    calculated_eta: Optional[datetime]
    remaining_distance_nm: Optional[float]
    assumed_speed_knots: Optional[float]
    delay_hours: Optional[float]
    eta_slippage_hours: Optional[float]
    schedule_status: str
    route_type: Optional[str]
    route_geojson: Optional[list[list[float]]]
    routed_lat: Optional[float]
    routed_lon: Optional[float]
    is_new_voyage: bool
    is_repeat_voyage: bool = False


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _shift_year_back_safely(dt: datetime) -> datetime:
    """Shift a datetime back by 1 year without crashing on leap day (Feb 29)."""
    try:
        return dt.replace(year=dt.year - 1)
    except ValueError:
        return dt.replace(year=dt.year - 1, day=28)


def estimate_speed_knots(last_speed: Optional[float]) -> float:
    """Estimate realistic transit speed (knots) from live SOG + tanker cruising prior."""
    if last_speed is not None and last_speed >= 4.0:
        blended = 0.7 * float(last_speed) + 0.3 * DEFAULT_CRUISING_SPEED_KNOTS
        return round(max(MIN_ASSUMED_SPEED_KNOTS, min(MAX_ASSUMED_SPEED_KNOTS, blended)), 1)
    return DEFAULT_CRUISING_SPEED_KNOTS


def classify_schedule_status(
    *,
    now: datetime,
    operational_state: Optional[str],
    match_method: str,
    dest_port: Optional[PortRecord],
    direct_dist_km: Optional[float],
    remaining_distance_nm: Optional[float],
    reported_eta: Optional[datetime],
    original_eta: Optional[datetime],
    calculated_eta: Optional[datetime],
    eta_updated_at: Optional[datetime] = None,
    voyage_started_at: Optional[datetime] = None,
    last_source: Optional[str] = None,
) -> tuple[str, Optional[float], Optional[float]]:
    """Return ``(schedule_status, delay_hours, eta_slippage_hours)``."""
    if match_method == "for_orders":
        return "for_orders", None, None

    if dest_port is None:
        return "unmapped", None, None

    # Check if vessel has already arrived at the destination port/anchorage
    if (
        direct_dist_km is not None
        and direct_dist_km <= ARRIVED_RADIUS_KM
        and operational_state in ("at_port", "anchored_waiting", "idle_drifting")
    ):
        delay = None
        if reported_eta is not None:
            delay = round((now - reported_eta).total_seconds() / 3600.0, 1)
        slippage = None
        if reported_eta is not None and original_eta is not None:
            slippage = round((reported_eta - original_eta).total_seconds() / 3600.0, 1)
        return "arrived", delay, slippage

    if reported_eta is None:
        return "unmapped", None, None

    slippage_hours: Optional[float] = None
    if original_eta is not None:
        raw_slippage = round((reported_eta - original_eta).total_seconds() / 3600.0, 1)
        if abs(raw_slippage) <= MAX_PLAUSIBLE_SLIPPAGE_HOURS:
            slippage_hours = raw_slippage

    hours_past_eta = (now - reported_eta).total_seconds() / 3600.0

    # Unconditional stale cutoff: ETAs >14 days in the past are un-cleared previous voyages
    if hours_past_eta > STALE_ETA_MAX_PAST_HOURS:
        return "stale_eta", None, slippage_hours

    # Past ETA while still >1,500 nm away (crew updated destination before updating ETA)
    if (
        hours_past_eta > ON_TIME_TOLERANCE_HOURS
        and remaining_distance_nm is not None
        and remaining_distance_nm > STALE_ETA_FAR_PAST_DIST_NM
    ):
        return "stale_eta", None, slippage_hours

    # Past ETA not refreshed by an AIS Type 5 packet in >5 days, or predating the current voyage
    if hours_past_eta > ON_TIME_TOLERANCE_HOURS:
        if eta_updated_at is not None:
            eta_age_hours = (now - eta_updated_at).total_seconds() / 3600.0
            if eta_age_hours > STALE_ETA_UNREFRESHED_HOURS:
                return "stale_eta", None, slippage_hours
            if voyage_started_at is not None and eta_updated_at < voyage_started_at - timedelta(hours=1):
                return "stale_eta", None, slippage_hours
        elif last_source == "hormuz_now" and hours_past_eta > STALE_ETA_NO_ETA_SOURCE_PAST_HOURS:
            # hormuz_now does not transmit ETA; a >48h past ETA without eta_updated_at is stale
            return "stale_eta", None, slippage_hours

    # Detect stale ETA left over from a previous voyage when far from destination
    if (
        hours_past_eta > STALE_ETA_PAST_HOURS
        and (remaining_distance_nm is None or remaining_distance_nm > STALE_ETA_MIN_DIST_NM)
    ):
        return "stale_eta", None, slippage_hours

    delay_hours: Optional[float] = None
    if calculated_eta is not None:
        delay_hours = round((calculated_eta - reported_eta).total_seconds() / 3600.0, 1)

    # Already past reported ETA while still en route
    if hours_past_eta > ON_TIME_TOLERANCE_HOURS:
        effective_delay = max(hours_past_eta, delay_hours or hours_past_eta)
        return "overdue", round(effective_delay, 1), slippage_hours

    effective_delay = delay_hours if delay_hours is not None else 0.0
    effective_slippage = slippage_hours if slippage_hours is not None else 0.0
    combined_delay = round(max(effective_delay, effective_slippage), 1)

    if effective_delay > SLIGHT_DELAY_MAX_HOURS or effective_slippage > SLIGHT_DELAY_MAX_HOURS:
        return "delayed", combined_delay, slippage_hours

    if effective_delay > ON_TIME_TOLERANCE_HOURS or effective_slippage > ON_TIME_TOLERANCE_HOURS:
        return "slight_delay", combined_delay, slippage_hours

    return "on_time", delay_hours, slippage_hours


def evaluate_vessel_schedule(
    *,
    vessel: Vessel,
    existing: Optional[VesselSchedule],
    resolver: DestinationResolver,
    now: datetime,
    force_reroute: bool = False,
) -> EvaluationResult:
    """Pure evaluation logic for a single vessel (unit-testable without DB)."""
    res = resolver.resolve(
        vessel.destination,
        vessel_lat=vessel.last_lat,
        vessel_lon=vessel.last_lon,
    )
    dest_port = res.port
    resolved_locode = dest_port.locode if dest_port else None
    reported_eta = _ensure_utc(vessel.eta)

    # Ignore obviously corrupted ETAs > 180 days in the future (leap-year safe)
    if reported_eta is not None and (reported_eta - now).total_seconds() > 180 * 86400:
        reported_eta = _shift_year_back_safely(reported_eta)

    prev_locode = existing.resolved_locode if existing else None
    is_new_voyage = bool(resolved_locode and resolved_locode != prev_locode)
    prev_orig = _ensure_utc(existing.original_eta) if existing else None
    is_repeat_voyage = bool(
        existing is not None
        and not is_new_voyage
        and resolved_locode
        and (
            existing.schedule_status in ("arrived", "stale_eta")
            or prev_orig is None
            or (now - prev_orig).total_seconds() / 3600.0 > STALE_ORIGINAL_ETA_PAST_HOURS
            or (
                reported_eta is not None
                and (reported_eta - prev_orig).total_seconds() / 3600.0 > MAX_PLAUSIBLE_SLIPPAGE_HOURS
            )
        )
    )

    if is_new_voyage or existing is None or is_repeat_voyage:
        original_eta = reported_eta
    else:
        original_eta = prev_orig or reported_eta

    direct_dist_km: Optional[float] = None
    remaining_nm: Optional[float] = None
    assumed_speed: Optional[float] = None
    calculated_eta: Optional[datetime] = None
    route_type: Optional[str] = None
    route_geojson: Optional[list[list[float]]] = None
    routed_lat: Optional[float] = existing.last_routed_lat if existing else None
    routed_lon: Optional[float] = existing.last_routed_lon if existing else None

    if dest_port is not None and vessel.last_lat is not None and vessel.last_lon is not None:
        direct_dist_km = haversine_km(
            vessel.last_lat, vessel.last_lon, dest_port.latitude, dest_port.longitude
        )

        # Decide whether we can reuse the cached sea route or need to recompute searoute
        can_reuse_route = (
            not force_reroute
            and not is_new_voyage
            and not is_repeat_voyage
            and existing is not None
            and existing.route_geojson is not None
            and existing.remaining_distance_nm is not None
            and existing.last_routed_lat is not None
            and existing.last_routed_lon is not None
        )
        if can_reuse_route:
            moved_nm = (
                haversine_km(
                    vessel.last_lat,
                    vessel.last_lon,
                    existing.last_routed_lat,
                    existing.last_routed_lon,
                )
                / KM_PER_NM
            )
            if moved_nm < REROUTE_MIN_MOVE_NM:
                remaining_nm = existing.remaining_distance_nm
                route_type = existing.route_type
                route_geojson = existing.route_geojson
            else:
                can_reuse_route = False

        if not can_reuse_route:
            route_res: SeaRouteResult = compute_sea_route(
                vessel.last_lat, vessel.last_lon, dest_port.latitude, dest_port.longitude
            )
            remaining_nm = route_res.distance_nm
            route_type = route_res.route_type
            route_geojson = route_res.coordinates_latlon
            routed_lat = vessel.last_lat
            routed_lon = vessel.last_lon

        assumed_speed = estimate_speed_knots(vessel.last_speed)
        if remaining_nm is not None and assumed_speed > 0:
            hours_remaining = remaining_nm / assumed_speed
            calculated_eta = now + timedelta(hours=hours_remaining)

    eta_updated_at = _ensure_utc(getattr(vessel, "eta_updated_at", None))
    voyage_started_at = (
        now
        if (is_new_voyage or is_repeat_voyage)
        else _ensure_utc(existing.voyage_started_at if existing else None)
    )
    last_source = getattr(vessel, "last_source", None)

    status, delay_hours, slippage_hours = classify_schedule_status(
        now=now,
        operational_state=vessel.operational_state,
        match_method=res.match_method,
        dest_port=dest_port,
        direct_dist_km=direct_dist_km,
        remaining_distance_nm=remaining_nm,
        reported_eta=reported_eta,
        original_eta=original_eta,
        calculated_eta=calculated_eta,
        eta_updated_at=eta_updated_at,
        voyage_started_at=voyage_started_at,
        last_source=last_source,
    )

    return EvaluationResult(
        resolved_locode=resolved_locode,
        resolved_port=dest_port,
        match_method=res.match_method,
        match_confidence=res.confidence,
        reported_eta=reported_eta,
        original_eta=original_eta,
        calculated_eta=calculated_eta,
        remaining_distance_nm=remaining_nm,
        assumed_speed_knots=assumed_speed,
        delay_hours=delay_hours,
        eta_slippage_hours=slippage_hours,
        schedule_status=status,
        route_type=route_type,
        route_geojson=route_geojson,
        routed_lat=routed_lat,
        routed_lon=routed_lon,
        is_new_voyage=is_new_voyage,
        is_repeat_voyage=is_repeat_voyage,
    )


class ScheduleEvaluator:
    """Background worker that periodically evaluates global vessel schedules."""

    def __init__(self) -> None:
        self._seeded = False

    async def run_periodic(self) -> None:
        """Evaluate active vessels every 5 minutes."""
        while True:
            try:
                await self.evaluate_all()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("Schedule evaluation error: %s", exc, exc_info=True)
            await asyncio.sleep(EVALUATE_INTERVAL_SECONDS)

    async def evaluate_all(self) -> dict[str, int]:
        """Evaluate all vessels seen in the last 24h in chunks and update ``vessel_schedules``."""
        t0 = time.time()
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=ACTIVE_WINDOW_HOURS)
        resolver = await asyncio.to_thread(get_destination_resolver)
        counts: dict[str, int] = {}
        errors = 0

        if not self._seeded:
            async with async_session() as seed_session:
                await ensure_unlocode_ports_seeded(seed_session)
                self._seeded = True

        # Fetch active commercial vessel MMSIs first in a short read-only session
        from app.utils.port_zones import commercial_tanker_filter

        async with async_session() as read_session:
            all_mmsis = list(
                (
                    await read_session.execute(
                        select(Vessel.mmsi)
                        .where(
                            Vessel.last_seen >= cutoff,
                            Vessel.last_lat.isnot(None),
                            Vessel.last_lon.isnot(None),
                            commercial_tanker_filter(Vessel),
                        )
                        .order_by(Vessel.mmsi)
                    )
                )
                .scalars()
                .all()
            )

        if not all_mmsis:
            return counts

        # Process in chunks so CPU-bound searoute runs off the event loop and DB transactions stay short
        for i in range(0, len(all_mmsis), EVAL_CHUNK_SIZE):
            chunk_mmsis = all_mmsis[i : i + EVAL_CHUNK_SIZE]
            async with async_session() as session:
                vessels = list(
                    (
                        await session.execute(
                            select(Vessel).where(Vessel.mmsi.in_(chunk_mmsis))
                        )
                    )
                    .scalars()
                    .all()
                )
                if not vessels:
                    continue

                existing_rows = list(
                    (
                        await session.execute(
                            select(VesselSchedule).where(VesselSchedule.mmsi.in_(chunk_mmsis))
                        )
                    )
                    .scalars()
                    .all()
                )
                existing_by_mmsi = {row.mmsi: row for row in existing_rows}

                open_hist_rows = list(
                    (
                        await session.execute(
                            select(VesselScheduleHistory)
                            .where(
                                VesselScheduleHistory.mmsi.in_(chunk_mmsis),
                                VesselScheduleHistory.outcome == "in_progress",
                            )
                            .order_by(desc(VesselScheduleHistory.voyage_started_at))
                        )
                    )
                    .scalars()
                    .all()
                )
                open_hist_by_mmsi: dict[int, VesselScheduleHistory] = {}
                for h in open_hist_rows:
                    open_hist_by_mmsi.setdefault(h.mmsi, h)

                # Run synchronous destination resolution + searoute off the asyncio event loop
                def _eval_chunk() -> list[tuple[Vessel, Optional[VesselSchedule], Optional[EvaluationResult], Optional[Exception]]]:
                    out = []
                    for v in vessels:
                        ex = existing_by_mmsi.get(v.mmsi)
                        try:
                            ev = evaluate_vessel_schedule(
                                vessel=v,
                                existing=ex,
                                resolver=resolver,
                                now=now,
                            )
                            out.append((v, ex, ev, None))
                        except Exception as exc:
                            out.append((v, ex, None, exc))
                    return out

                chunk_results = await asyncio.to_thread(_eval_chunk)

                for vessel, existing, ev, exc in chunk_results:
                    if exc is not None or ev is None:
                        errors += 1
                        logger.warning(
                            "Schedule evaluation failed for MMSI %s: %s",
                            vessel.mmsi,
                            exc,
                        )
                        continue

                    counts[ev.schedule_status] = counts.get(ev.schedule_status, 0) + 1

                    if existing is None:
                        sched = VesselSchedule(
                            mmsi=vessel.mmsi,
                            raw_destination=vessel.destination,
                            resolved_locode=ev.resolved_locode,
                            match_method=ev.match_method,
                            match_confidence=ev.match_confidence,
                            reported_eta=ev.reported_eta,
                            original_eta=ev.original_eta,
                            calculated_eta=ev.calculated_eta,
                            remaining_distance_nm=ev.remaining_distance_nm,
                            assumed_speed_knots=ev.assumed_speed_knots,
                            delay_hours=ev.delay_hours,
                            eta_slippage_hours=ev.eta_slippage_hours,
                            schedule_status=ev.schedule_status,
                            route_type=ev.route_type,
                            route_geojson=ev.route_geojson,
                            last_routed_lat=ev.routed_lat,
                            last_routed_lon=ev.routed_lon,
                            voyage_started_at=now if ev.resolved_locode else None,
                            evaluated_at=now,
                        )
                        session.add(sched)
                        if ev.resolved_locode and ev.schedule_status != "arrived":
                            session.add(
                                VesselScheduleHistory(
                                    id=uuid.uuid4(),
                                    mmsi=vessel.mmsi,
                                    resolved_locode=ev.resolved_locode,
                                    raw_destination=vessel.destination,
                                    voyage_started_at=now,
                                    original_eta=ev.original_eta,
                                    final_reported_eta=ev.reported_eta,
                                    outcome="in_progress",
                                )
                            )
                    else:
                        prev_reported = _ensure_utc(existing.reported_eta)
                        existing.raw_destination = vessel.destination
                        existing.resolved_locode = ev.resolved_locode
                        existing.match_method = ev.match_method
                        existing.match_confidence = ev.match_confidence
                        existing.reported_eta = ev.reported_eta
                        existing.original_eta = ev.original_eta
                        existing.calculated_eta = ev.calculated_eta
                        existing.remaining_distance_nm = ev.remaining_distance_nm
                        existing.assumed_speed_knots = ev.assumed_speed_knots
                        existing.delay_hours = ev.delay_hours
                        existing.eta_slippage_hours = ev.eta_slippage_hours
                        existing.schedule_status = ev.schedule_status
                        existing.route_type = ev.route_type
                        existing.route_geojson = ev.route_geojson
                        existing.last_routed_lat = ev.routed_lat
                        existing.last_routed_lon = ev.routed_lon
                        if ev.is_new_voyage or ev.is_repeat_voyage:
                            existing.voyage_started_at = now
                        existing.evaluated_at = now

                        self._update_history(
                            session=session,
                            vessel=vessel,
                            ev=ev,
                            open_hist=open_hist_by_mmsi.get(vessel.mmsi),
                            prev_reported_eta=prev_reported,
                            now=now,
                        )

                await session.commit()

        elapsed = time.time() - t0
        logger.info(
            "Schedule evaluation complete in %.1fs (%d vessels, %d errors): %s",
            elapsed,
            len(all_mmsis),
            errors,
            counts,
        )
        return counts

    def _update_history(
        self,
        *,
        session: AsyncSession,
        vessel: Vessel,
        ev: EvaluationResult,
        open_hist: Optional[VesselScheduleHistory],
        prev_reported_eta: Optional[datetime],
        now: datetime,
    ) -> None:
        """Maintain voyage schedule history for ETA creep and arrival completion."""
        if ev.is_new_voyage or ev.is_repeat_voyage:
            if open_hist is not None:
                open_hist.outcome = "rerouted"
                open_hist.final_reported_eta = prev_reported_eta
            if ev.resolved_locode and ev.schedule_status != "arrived":
                session.add(
                    VesselScheduleHistory(
                        id=uuid.uuid4(),
                        mmsi=vessel.mmsi,
                        resolved_locode=ev.resolved_locode,
                        raw_destination=vessel.destination,
                        voyage_started_at=now,
                        original_eta=ev.original_eta,
                        final_reported_eta=ev.reported_eta,
                        outcome="in_progress",
                    )
                )
            return

        if open_hist is None:
            if ev.resolved_locode and ev.schedule_status not in ("arrived", "for_orders", "unmapped"):
                session.add(
                    VesselScheduleHistory(
                        id=uuid.uuid4(),
                        mmsi=vessel.mmsi,
                        resolved_locode=ev.resolved_locode,
                        raw_destination=vessel.destination,
                        voyage_started_at=now,
                        original_eta=ev.original_eta,
                        final_reported_eta=ev.reported_eta,
                        outcome="in_progress",
                    )
                )
            return

        # Record significant ETA updates ("ETA creep")
        if ev.reported_eta is not None and prev_reported_eta is not None:
            shift_h = abs((ev.reported_eta - prev_reported_eta).total_seconds()) / 3600.0
            if shift_h >= ETA_SLIPPAGE_LOG_THRESHOLD_HOURS:
                open_hist.eta_updates_count = (open_hist.eta_updates_count or 0) + 1
                open_hist.final_reported_eta = ev.reported_eta
                if ev.eta_slippage_hours is not None:
                    prev_max = open_hist.max_slippage_hours or 0.0
                    if ev.eta_slippage_hours > prev_max:
                        open_hist.max_slippage_hours = ev.eta_slippage_hours

        # Mark arrival when vessel enters port/anchorage near destination
        if ev.schedule_status == "arrived":
            if open_hist.actual_arrival_at is None:
                open_hist.actual_arrival_at = now
                base_eta = _ensure_utc(open_hist.original_eta) or _ensure_utc(open_hist.final_reported_eta)
                if base_eta is not None:
                    transit_delay = round((now - base_eta).total_seconds() / 3600.0, 1)
                    open_hist.transit_delay_hours = transit_delay
                    open_hist.outcome = (
                        "arrived_late" if transit_delay > ON_TIME_TOLERANCE_HOURS else "arrived_on_time"
                    )
                else:
                    open_hist.outcome = "arrived_on_time"
            if vessel.operational_state == "at_port" and open_hist.actual_berth_at is None:
                open_hist.actual_berth_at = now
                if open_hist.actual_arrival_at is not None:
                    open_hist.anchorage_wait_hours = round(
                        (now - _ensure_utc(open_hist.actual_arrival_at)).total_seconds() / 3600.0, 1
                    )
