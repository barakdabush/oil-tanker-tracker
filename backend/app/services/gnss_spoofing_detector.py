"""Regional GNSS spoofing / electronic warfare (EW) sink detector, backfill, and KPI aggregator."""

from __future__ import annotations

import asyncio
import logging
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import delete, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import GNSSSpoofingEvent, Vessel, VesselPosition
from app.schemas import (
    GNSSSpoofingEventResponse,
    GNSSSpoofingKPIs,
    GNSSSpoofingOverviewResponse,
    SpoofingSampleVessel,
)
from app.utils.geo import _ensure_utc, haversine_km, is_valid_coordinate
from app.utils.port_zones import commercial_tanker_filter

logger = logging.getLogger(__name__)

# Physical impossibility threshold: >= 5 commercial oil tankers (>60m) collapsed within 150m
# of the SAME coordinate (no transitive BFS chaining) inside a 60-minute window.
# Eliminates dense port/berth/anchorage false positives (e.g. Rotterdam, Singapore) while
# catching true GNSS spoofing point-sinks (e.g. Fujairah offshore 41+ ships in 110m).
SINK_CELL_DEG = 0.002  # ~220m at equator
SINK_MERGE_RADIUS_KM = 0.15
MIN_SINK_VESSELS = 5
EVENT_MERGE_RADIUS_KM = 2.0
EVENT_MERGE_GAP_HOURS = 3.0
ACTIVE_STALE_MINUTES = 90
IMPOSSIBLE_TANKER_SPEED_KN = 35.0
BBL_PER_DWT_TON = 7.33
MAX_SAMPLE_VESSELS = 20

SEVERITY_RANK = {"none": 0, "moderate": 1, "high": 2, "severe": 3}

# Named maritime corridors for readable region labels
MARITIME_REGIONS: list[tuple[str, float, float, float, float]] = [
    ("Gulf of Oman / Fujairah", 23.0, 55.8, 26.2, 60.5),
    ("Strait of Hormuz", 25.4, 54.0, 27.5, 57.2),
    ("Persian Gulf", 24.0, 47.5, 30.5, 55.8),
    ("Red Sea / Bab el-Mandeb", 11.0, 41.0, 16.0, 45.5),
    ("Red Sea", 16.0, 32.0, 28.0, 43.0),
    ("Suez / Eastern Med", 28.0, 29.0, 36.5, 36.5),
    ("Eastern Mediterranean", 31.0, 22.0, 38.0, 36.5),
    ("Black Sea / Turkish Straits", 40.0, 27.0, 47.5, 42.0),
    ("Strait of Malacca / Singapore", 0.5, 98.0, 7.0, 105.5),
    ("South China Sea", 7.0, 105.0, 24.0, 122.0),
    ("English Channel / North Sea", 49.0, -5.5, 57.5, 10.0),
    ("Baltic / Danish Straits", 53.5, 9.5, 61.0, 30.5),
    ("US Gulf Coast", 24.5, -98.0, 30.5, -82.0),
]


def classify_spoofing_severity(vessel_count: int) -> str:
    if vessel_count >= 25:
        return "severe"
    if vessel_count >= 10:
        return "high"
    return "moderate"


def resolve_maritime_region(lat: float, lon: float) -> str:
    for name, lat_min, lon_min, lat_max, lon_max in MARITIME_REGIONS:
        if lat_min <= lat <= lat_max and lon_min <= lon <= lon_max:
            return name
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"Open Ocean ({abs(lat):.1f}°{ns}, {abs(lon):.1f}°{ew})"


def dwt_to_mbbl(dwt: float) -> float:
    return round((max(0.0, float(dwt)) * BBL_PER_DWT_TON) / 1_000_000.0, 2)


@dataclass
class DetectedSinkCluster:
    center_lat: float
    center_lon: float
    radius_km: float
    started_at: datetime
    last_seen_at: datetime
    vessel_count: int
    mmsis: set[int]
    vessel_meta: dict[int, dict[str, Any]]


def detect_spoofing_sinks_in_slice(
    rows: Iterable[Any],
    *,
    min_vessels: int = MIN_SINK_VESSELS,
    merge_radius_km: float = SINK_MERGE_RADIUS_KM,
) -> list[DetectedSinkCluster]:
    """Identify tight point-sink clusters (>=min_vessels distinct tankers within merge_radius_km of one anchor).

    Uses strict star-clustering (not transitive BFS) so linear berths or crowded anchorages
    (e.g. Rotterdam, Singapore) never chain together into false spoofing events.
    """
    # Keep latest fix per MMSI inside this time slice
    by_mmsi: dict[int, tuple[datetime, float, float, dict[str, Any]]] = {}
    for r in rows:
        lat = getattr(r, "latitude", None)
        lon = getattr(r, "longitude", None)
        if not is_valid_coordinate(lat, lon):
            continue
        mmsi = int(r.mmsi)
        ts = _ensure_utc(getattr(r, "time", None) or getattr(r, "last_seen", None) or datetime.now(timezone.utc))
        prev = by_mmsi.get(mmsi)
        if prev is None or ts >= prev[0]:
            by_mmsi[mmsi] = (
                ts,
                float(lat),
                float(lon),
                {
                    "mmsi": mmsi,
                    "name": getattr(r, "name", None),
                    "flag": getattr(r, "flag", None),
                    "dwt": getattr(r, "dwt", None),
                },
            )

    if len(by_mmsi) < min_vessels:
        return []

    # Bucket into ~220m grid cells
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for mmsi, (_, lat, lon, _) in by_mmsi.items():
        grid[(int(math.floor(lat / SINK_CELL_DEG)), int(math.floor(lon / SINK_CELL_DEG)))].append(mmsi)

    # Compute tight star-neighborhood for every candidate vessel
    candidates: list[tuple[int, int, list[int]]] = []
    for mmsi, (_, lat, lon, _) in by_mmsi.items():
        ci = int(math.floor(lat / SINK_CELL_DEG))
        cj = int(math.floor(lon / SINK_CELL_DEG))
        members: list[int] = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for other in grid.get((ci + di, cj + dj), ()):
                    _, olat, olon, _ = by_mmsi[other]
                    if haversine_km(lat, lon, olat, olon) <= merge_radius_km:
                        members.append(other)
        if len(members) >= min_vessels:
            candidates.append((len(members), mmsi, members))

    # Greedily extract densest non-overlapping point sinks
    candidates.sort(key=lambda item: item[0], reverse=True)
    assigned: set[int] = set()
    clusters: list[DetectedSinkCluster] = []

    for _, _, raw_members in candidates:
        comp = [m for m in raw_members if m not in assigned]
        if len(comp) < min_vessels:
            continue
        assigned.update(comp)

        lats = [by_mmsi[m][1] for m in comp]
        lons = [by_mmsi[m][2] for m in comp]
        times = [by_mmsi[m][0] for m in comp]
        center_lat = sum(lats) / len(lats)
        center_lon = sum(lons) / len(lons)
        max_r = max((haversine_km(center_lat, center_lon, la, lo) for la, lo in zip(lats, lons)), default=0.05)

        clusters.append(
            DetectedSinkCluster(
                center_lat=round(center_lat, 5),
                center_lon=round(center_lon, 5),
                radius_km=round(max(0.05, max_r), 3),
                started_at=min(times),
                last_seen_at=max(times),
                vessel_count=len(comp),
                mmsis=set(comp),
                vessel_meta={m: by_mmsi[m][3] for m in comp},
            )
        )

    clusters.sort(key=lambda c: c.vessel_count, reverse=True)
    return clusters


def identify_spoofed_point_keys(
    points_by_mmsi: dict[int, list[Any]],
    *,
    bucket_minutes: int = 60,
    min_vessels: int = MIN_SINK_VESSELS,
) -> set[tuple[int, float]]:
    """Return `(mmsi, epoch_sec)` keys for points belonging to GNSS spoofing sinks or impossible speeds (>35 kn)."""
    spoofed: set[tuple[int, float]] = set()
    by_bucket: dict[int, list[tuple[int, float, float, float]]] = defaultdict(list)

    for mmsi, pts in points_by_mmsi.items():
        for p in pts:
            ts = _ensure_utc(p.time).timestamp()
            spd = getattr(p, "speed", None)
            if spd is not None and spd > IMPOSSIBLE_TANKER_SPEED_KN:
                spoofed.add((mmsi, ts))
            bucket = int(ts // (bucket_minutes * 60))
            by_bucket[bucket].append((mmsi, ts, float(p.latitude), float(p.longitude)))

    for _, entries in by_bucket.items():
        if len(entries) < min_vessels:
            continue
        # Bucket spatially inside this time slice
        grid: dict[tuple[int, int], list[tuple[int, float, float, float]]] = defaultdict(list)
        for item in entries:
            _, _, lat, lon = item
            grid[(int(math.floor(lat / SINK_CELL_DEG)), int(math.floor(lon / SINK_CELL_DEG)))].append(item)

        for (ci, cj), cell_items in grid.items():
            # Gather 3x3 neighborhood
            neigh: list[tuple[int, float, float, float]] = []
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    neigh.extend(grid.get((ci + di, cj + dj), ()))
            distinct_mmsis = {it[0] for it in neigh}
            if len(distinct_mmsis) < min_vessels:
                continue
            for mmsi, ts, lat, lon in cell_items:
                # Confirm >= min_vessels distinct vessels within SINK_MERGE_RADIUS_KM of this fix
                close_mmsis = {
                    nm
                    for nm, _, nlat, nlon in neigh
                    if haversine_km(lat, lon, nlat, nlon) <= SINK_MERGE_RADIUS_KM
                }
                if len(close_mmsis) >= min_vessels:
                    spoofed.add((mmsi, ts))

    return spoofed


def _merge_sample_vessels(
    existing_samples: list[dict[str, Any]],
    new_meta: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    by_mmsi: dict[int, dict[str, Any]] = {}
    for item in existing_samples or []:
        m = item.get("mmsi")
        if m is not None:
            by_mmsi[int(m)] = item
    for m, meta in new_meta.items():
        by_mmsi[int(m)] = {
            "mmsi": int(m),
            "name": meta.get("name"),
            "flag": meta.get("flag"),
            "dwt": meta.get("dwt"),
        }
    # Sort by DWT desc then name so largest impacted tankers appear first
    ranked = sorted(
        by_mmsi.values(),
        key=lambda x: (float(x.get("dwt") or 0.0), str(x.get("name") or "")),
        reverse=True,
    )
    return ranked[:MAX_SAMPLE_VESSELS]


def _sum_impacted_dwt(
    existing_dwt: float,
    existing_mmsis: set[int],
    new_meta: dict[int, dict[str, Any]],
) -> float:
    total = float(existing_dwt or 0.0)
    for mmsi, meta in new_meta.items():
        if mmsi not in existing_mmsis:
            dwt = meta.get("dwt")
            if dwt is not None and dwt > 0:
                total += float(dwt)
    return round(total, 1)


def _merge_clusters_into_events(
    slices_clusters: list[DetectedSinkCluster],
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    """Collapse chronological sink detections within 5 km and <= 3h gap into consolidated events."""
    ordered = sorted(slices_clusters, key=lambda c: c.started_at)
    events: list[dict[str, Any]] = []

    for cl in ordered:
        matched: Optional[dict[str, Any]] = None
        for ev in reversed(events):
            gap_h = (cl.started_at - ev["last_seen_at"]).total_seconds() / 3600.0
            if gap_h > EVENT_MERGE_GAP_HOURS:
                continue
            if haversine_km(ev["center_lat"], ev["center_lon"], cl.center_lat, cl.center_lon) <= EVENT_MERGE_RADIUS_KM:
                matched = ev
                break

        if matched is None:
            impacted_dwt = sum(
                float(m.get("dwt"))
                for m in cl.vessel_meta.values()
                if m.get("dwt") is not None and float(m.get("dwt")) > 0
            )
            events.append(
                {
                    "region_name": resolve_maritime_region(cl.center_lat, cl.center_lon),
                    "center_lat": cl.center_lat,
                    "center_lon": cl.center_lon,
                    "radius_km": cl.radius_km,
                    "started_at": cl.started_at,
                    "last_seen_at": cl.last_seen_at,
                    "peak_vessel_count": cl.vessel_count,
                    "mmsis": set(cl.mmsis),
                    "impacted_dwt": round(impacted_dwt, 1),
                    "sample_vessels": _merge_sample_vessels([], cl.vessel_meta),
                }
            )
        else:
            matched["impacted_dwt"] = _sum_impacted_dwt(
                matched["impacted_dwt"], matched["mmsis"], cl.vessel_meta
            )
            matched["mmsis"].update(cl.mmsis)
            matched["peak_vessel_count"] = max(matched["peak_vessel_count"], cl.vessel_count)
            matched["radius_km"] = round(max(matched["radius_km"], cl.radius_km), 2)
            if cl.last_seen_at > matched["last_seen_at"]:
                matched["last_seen_at"] = cl.last_seen_at
            matched["sample_vessels"] = _merge_sample_vessels(matched["sample_vessels"], cl.vessel_meta)

    stale_cutoff = now - timedelta(minutes=ACTIVE_STALE_MINUTES)
    for ev in events:
        total_cnt = len(ev["mmsis"])
        ev["total_vessel_count"] = total_cnt
        ev["severity"] = classify_spoofing_severity(max(ev["peak_vessel_count"], total_cnt))
        if ev["last_seen_at"] >= stale_cutoff:
            ev["status"] = "active"
            ev["ended_at"] = None
        else:
            ev["status"] = "ended"
            ev["ended_at"] = ev["last_seen_at"]

    return events


async def build_spoofing_overview(
    db: AsyncSession,
    *,
    hours: int = 168,
    status: Optional[str] = None,
    limit: int = 50,
    now: Optional[datetime] = None,
) -> GNSSSpoofingOverviewResponse:
    """Query gnss_spoofing_events and compute KPI summary + event list."""
    utc_now = _ensure_utc(now or datetime.now(timezone.utc))
    cutoff_window = utc_now - timedelta(hours=hours)
    cutoff_14d = utc_now - timedelta(days=14)
    cutoff_7d = utc_now - timedelta(days=7)
    cutoff_24h = utc_now - timedelta(hours=24)

    # Fetch last 14 days for KPI + 7d trend computation
    all_recent = list(
        (
            await db.execute(
                select(GNSSSpoofingEvent)
                .where(GNSSSpoofingEvent.last_seen_at >= min(cutoff_14d, cutoff_window))
                .order_by(desc(GNSSSpoofingEvent.last_seen_at))
            )
        )
        .scalars()
        .all()
    )

    active_zones = 0
    events_24h = 0
    events_7d = 0
    events_prev_7d = 0
    mmsis_24h: set[int] = set()
    mmsis_7d: set[int] = set()
    dwt_24h = 0.0
    dwt_7d = 0.0
    peak_sev_24h = "none"
    region_counts_7d: Counter[str] = Counter()

    for ev in all_recent:
        last_seen = _ensure_utc(ev.last_seen_at)
        ev_mmsis = [int(m) for m in (ev.affected_mmsis or [])]
        if ev.status == "active":
            active_zones += 1
        if last_seen >= cutoff_24h:
            events_24h += 1
            mmsis_24h.update(ev_mmsis)
            dwt_24h += float(ev.impacted_dwt or 0.0)
            if SEVERITY_RANK.get(ev.severity, 0) > SEVERITY_RANK.get(peak_sev_24h, 0):
                peak_sev_24h = ev.severity
        if last_seen >= cutoff_7d:
            events_7d += 1
            mmsis_7d.update(ev_mmsis)
            dwt_7d += float(ev.impacted_dwt or 0.0)
            region_counts_7d[ev.region_name] += max(1, int(ev.total_vessel_count or 1))
        elif last_seen >= cutoff_14d:
            events_prev_7d += 1

    if events_7d > events_prev_7d + 1 or (events_prev_7d == 0 and events_7d >= 2):
        trend_7d = "escalating"
    elif events_7d + 1 < events_prev_7d:
        trend_7d = "subsiding"
    else:
        trend_7d = "stable"

    most_affected_region = region_counts_7d.most_common(1)[0][0] if region_counts_7d else None

    kpis = GNSSSpoofingKPIs(
        active_zones=active_zones,
        events_24h=events_24h,
        events_7d=events_7d,
        impacted_tankers_24h=len(mmsis_24h),
        impacted_tankers_7d=len(mmsis_7d),
        impacted_dwt_24h=round(dwt_24h, 1),
        impacted_dwt_7d=round(dwt_7d, 1),
        estimated_mbbl_24h=dwt_to_mbbl(dwt_24h),
        peak_severity_24h=peak_sev_24h,
        trend_7d=trend_7d,
        most_affected_region=most_affected_region,
    )

    filtered: list[GNSSSpoofingEventResponse] = []
    for ev in all_recent:
        if _ensure_utc(ev.last_seen_at) < cutoff_window:
            continue
        if status and ev.status != status:
            continue
        samples = [
            SpoofingSampleVessel(
                mmsi=int(s["mmsi"]),
                name=s.get("name"),
                flag=s.get("flag"),
                dwt=s.get("dwt"),
            )
            for s in (ev.sample_vessels or [])
            if isinstance(s, dict) and s.get("mmsi") is not None
        ]
        filtered.append(
            GNSSSpoofingEventResponse(
                id=ev.id,
                region_name=ev.region_name,
                center_lat=ev.center_lat,
                center_lon=ev.center_lon,
                radius_km=ev.radius_km,
                started_at=ev.started_at,
                last_seen_at=ev.last_seen_at,
                ended_at=ev.ended_at,
                status=ev.status,
                severity=ev.severity,
                peak_vessel_count=ev.peak_vessel_count,
                total_vessel_count=ev.total_vessel_count,
                impacted_dwt=round(float(ev.impacted_dwt or 0.0), 1),
                estimated_mbbl=dwt_to_mbbl(float(ev.impacted_dwt or 0.0)),
                sample_vessels=samples,
            )
        )
        if len(filtered) >= limit:
            break

    return GNSSSpoofingOverviewResponse(kpis=kpis, events=filtered)


class GNSSSpoofingDetector:
    """Periodic worker detecting live & historical regional GNSS spoofing sinks."""

    async def backfill_history(self, days: int = 7) -> int:
        """Scan recent days of vessel_positions in 1-day chunks to populate historical EW events."""
        now = datetime.now(timezone.utc)
        all_clusters: list[DetectedSinkCluster] = []

        async with async_session() as session:
            for day_offset in range(days, 0, -1):
                day_start = now - timedelta(days=day_offset)
                day_end = min(day_start + timedelta(days=1), now)
                rows = (
                    await session.execute(
                        select(
                            VesselPosition.mmsi,
                            VesselPosition.time,
                            VesselPosition.latitude,
                            VesselPosition.longitude,
                            Vessel.name,
                            Vessel.flag,
                            Vessel.dwt,
                        )
                        .join(Vessel, Vessel.mmsi == VesselPosition.mmsi)
                        .where(
                            VesselPosition.time.between(day_start, day_end),
                            commercial_tanker_filter(Vessel),
                        )
                    )
                ).all()

                # Bucket day into 1-hour slices for sink detection
                by_hour: dict[int, list[Any]] = defaultdict(list)
                for r in rows:
                    hr = int(_ensure_utc(r.time).timestamp() // 3600)
                    by_hour[hr].append(r)

                for hr in sorted(by_hour.keys()):
                    all_clusters.extend(detect_spoofing_sinks_in_slice(by_hour[hr]))

            merged = _merge_clusters_into_events(all_clusters, now=now)
            if not merged:
                return 0

            created = 0
            for ev in merged:
                session.add(
                    GNSSSpoofingEvent(
                        region_name=ev["region_name"],
                        center_lat=ev["center_lat"],
                        center_lon=ev["center_lon"],
                        radius_km=ev["radius_km"],
                        started_at=ev["started_at"],
                        last_seen_at=ev["last_seen_at"],
                        ended_at=ev["ended_at"],
                        status=ev["status"],
                        severity=ev["severity"],
                        peak_vessel_count=ev["peak_vessel_count"],
                        total_vessel_count=ev["total_vessel_count"],
                        impacted_dwt=ev["impacted_dwt"],
                        affected_mmsis=sorted(ev["mmsis"]),
                        sample_vessels=ev["sample_vessels"],
                    )
                )
                created += 1
            await session.commit()
            logger.info("Backfilled %d historical GNSS spoofing events (%d days)", created, days)
            return created

    async def run_once(self) -> dict[str, int]:
        """Scan live vessels (last 60m) for active GNSS spoofing sinks and close stale events."""
        now = datetime.now(timezone.utc)
        active_cutoff = now - timedelta(minutes=60)
        stale_cutoff = now - timedelta(minutes=ACTIVE_STALE_MINUTES)

        async with async_session() as session:
            # Purge any legacy wide-chaining rows (radius_km >= 0.45 from pre-150m star-clustering)
            legacy_count = (
                await session.execute(
                    select(func.count(GNSSSpoofingEvent.id)).where(GNSSSpoofingEvent.radius_km >= 0.45)
                )
            ).scalar() or 0
            if legacy_count > 0:
                await session.execute(delete(GNSSSpoofingEvent))
                await session.commit()
                logger.info(
                    "Purged %d legacy wide-radius GNSS spoofing rows; running strict 150m point-sink backfill",
                    legacy_count,
                )

            # One-time 7-day backfill if table is completely empty
            existing_count = (await session.execute(select(func.count(GNSSSpoofingEvent.id)))).scalar() or 0
            if existing_count == 0:
                await self.backfill_history(days=7)

            # Query recently-reporting commercial tankers
            rows = (
                await session.execute(
                    select(
                        Vessel.mmsi,
                        Vessel.last_seen.label("time"),
                        Vessel.last_lat.label("latitude"),
                        Vessel.last_lon.label("longitude"),
                        Vessel.name,
                        Vessel.flag,
                        Vessel.dwt,
                    ).where(
                        Vessel.last_lat.isnot(None),
                        Vessel.last_lon.isnot(None),
                        Vessel.last_seen >= active_cutoff,
                        commercial_tanker_filter(Vessel),
                    )
                )
            ).all()

            clusters = detect_spoofing_sinks_in_slice(rows)

            open_events = list(
                (
                    await session.execute(
                        select(GNSSSpoofingEvent).where(GNSSSpoofingEvent.status == "active")
                    )
                )
                .scalars()
                .all()
            )

            opened = 0
            updated = 0
            closed = 0

            for cl in clusters:
                matched: Optional[GNSSSpoofingEvent] = None
                for ev in open_events:
                    if haversine_km(ev.center_lat, ev.center_lon, cl.center_lat, cl.center_lon) <= EVENT_MERGE_RADIUS_KM:
                        matched = ev
                        break

                if matched is None:
                    impacted_dwt = sum(
                        float(m.get("dwt"))
                        for m in cl.vessel_meta.values()
                        if m.get("dwt") is not None and float(m.get("dwt")) > 0
                    )
                    new_ev = GNSSSpoofingEvent(
                        region_name=resolve_maritime_region(cl.center_lat, cl.center_lon),
                        center_lat=cl.center_lat,
                        center_lon=cl.center_lon,
                        radius_km=cl.radius_km,
                        started_at=cl.started_at,
                        last_seen_at=cl.last_seen_at,
                        ended_at=None,
                        status="active",
                        severity=classify_spoofing_severity(cl.vessel_count),
                        peak_vessel_count=cl.vessel_count,
                        total_vessel_count=cl.vessel_count,
                        impacted_dwt=round(impacted_dwt, 1),
                        affected_mmsis=sorted(cl.mmsis),
                        sample_vessels=_merge_sample_vessels([], cl.vessel_meta),
                    )
                    session.add(new_ev)
                    open_events.append(new_ev)
                    opened += 1
                else:
                    prev_mmsis = {int(m) for m in (matched.affected_mmsis or [])}
                    matched.impacted_dwt = _sum_impacted_dwt(matched.impacted_dwt, prev_mmsis, cl.vessel_meta)
                    prev_mmsis.update(cl.mmsis)
                    matched.affected_mmsis = sorted(prev_mmsis)
                    matched.total_vessel_count = len(prev_mmsis)
                    matched.peak_vessel_count = max(int(matched.peak_vessel_count or 0), cl.vessel_count)
                    matched.severity = classify_spoofing_severity(
                        max(matched.peak_vessel_count, matched.total_vessel_count)
                    )
                    matched.radius_km = round(max(float(matched.radius_km or 0.5), cl.radius_km), 2)
                    if cl.last_seen_at > _ensure_utc(matched.last_seen_at):
                        matched.last_seen_at = cl.last_seen_at
                    matched.sample_vessels = _merge_sample_vessels(matched.sample_vessels or [], cl.vessel_meta)
                    updated += 1

            for ev in open_events:
                if _ensure_utc(ev.last_seen_at) < stale_cutoff:
                    ev.status = "ended"
                    ev.ended_at = ev.last_seen_at
                    closed += 1

            if opened or updated or closed:
                await session.commit()
                logger.info(
                    "GNSS spoofing scan complete: opened=%d updated=%d closed=%d active_clusters=%d",
                    opened,
                    updated,
                    closed,
                    len(clusters),
                )
            return {"opened": opened, "updated": updated, "closed": closed}

    async def run_periodic(self, interval_seconds: int = 300, initial_delay_seconds: int = 45) -> None:
        """Run GNSS spoofing detection every 5 minutes."""
        try:
            if initial_delay_seconds > 0:
                await asyncio.sleep(initial_delay_seconds)
            while True:
                try:
                    await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.error("GNSS spoofing detector cycle failed: %s", exc)
                await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            logger.info("GNSS spoofing detector worker cancelled")
