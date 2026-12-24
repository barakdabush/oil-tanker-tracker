"""Area vessel movement replay service (TimescaleDB time-window + viewport tracks)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OfacSanctionedVessel, Vessel, VesselPosition
from app.schemas import VesselReplayResponse, VesselReplayTrack
from app.services.gnss_spoofing_detector import identify_spoofed_point_keys
from app.utils.cargo import sourced_dwt
from app.utils.geo import _ensure_utc, despike_positions, is_valid_coordinate
from app.utils.port_zones import commercial_tanker_filter

MIN_REPLAY_HOURS = 1.0
MAX_REPLAY_HOURS = 168.0  # 7 days
MAX_BBOX_LAT_SPAN = 45.0
MAX_BBOX_LON_SPAN = 60.0
BOUNDARY_PAD_HOURS = 2.0
MAX_POINTS_PER_VESSEL = 400
DEFAULT_MAX_VESSELS = 250
HARD_MAX_VESSELS = 500


def validate_replay_bbox(
    lat_min: float,
    lon_min: float,
    lat_max: float,
    lon_max: float,
) -> tuple[float, float, float, float]:
    """Validate and normalize viewport bounds, enforcing reasonable area limits."""
    if not (-90.0 <= lat_min <= 90.0 and -90.0 <= lat_max <= 90.0):
        raise ValueError("Latitude bounds must be within [-90, 90].")
    if lat_min >= lat_max:
        raise ValueError("lat_min must be strictly less than lat_max.")

    # Clamp/normalize longitudes that Leaflet can emit when zoomed out or panned past +-180
    raw_lon_span = lon_max - lon_min
    if raw_lon_span >= 360.0:
        raise ValueError(
            f"Selected area is too wide (longitude span {raw_lon_span:.1f}° exceeds {MAX_BBOX_LON_SPAN:.0f}°). "
            "Please zoom in to a smaller region before running replay."
        )

    def _wrap_lon(lon: float) -> float:
        wrapped = ((lon + 180.0) % 360.0) - 180.0
        # Preserve +180.0 when input was +180.0
        if wrapped == -180.0 and lon > 0:
            return 180.0
        return wrapped

    norm_lon_min = _wrap_lon(lon_min)
    norm_lon_max = _wrap_lon(lon_max)

    lat_span = lat_max - lat_min
    lon_span = (
        norm_lon_max - norm_lon_min
        if norm_lon_min <= norm_lon_max
        else (180.0 - norm_lon_min) + (norm_lon_max + 180.0)
    )

    if lat_span > MAX_BBOX_LAT_SPAN or lon_span > MAX_BBOX_LON_SPAN:
        raise ValueError(
            f"Selected area is too large ({lat_span:.1f}° × {lon_span:.1f}°; max {MAX_BBOX_LAT_SPAN:.0f}° × {MAX_BBOX_LON_SPAN:.0f}°). "
            "Please zoom in to a smaller region before running replay."
        )
    if lon_span <= 0.0:
        raise ValueError("lon_min and lon_max must define a non-empty longitude range.")

    return (
        round(lat_min, 5),
        round(norm_lon_min, 5),
        round(lat_max, 5),
        round(norm_lon_max, 5),
    )


def _trim_padded_track(
    rows: list[Any],
    start_time: datetime,
    end_time: datetime,
) -> list[Any]:
    """Keep points inside [start_time, end_time] plus at most one boundary point on each side."""
    before: Optional[Any] = None
    inside: list[Any] = []
    after: Optional[Any] = None

    for row in rows:
        t = _ensure_utc(row.time)
        if t < start_time:
            before = row
        elif t <= end_time:
            inside.append(row)
        else:
            if after is None:
                after = row
            break

    # Require at least one fix inside the window, or fixes straddling the window
    if not inside and not (before is not None and after is not None):
        return []

    trimmed: list[Any] = []
    if before is not None:
        trimmed.append(before)
    trimmed.extend(inside)
    if after is not None:
        trimmed.append(after)
    return trimmed


def _downsample_track(rows: list[Any], max_points: int = MAX_POINTS_PER_VESSEL) -> list[Any]:
    """Evenly downsample a vessel track while preserving endpoints."""
    if max_points <= 0 or len(rows) <= max_points:
        return rows
    step = (len(rows) - 1) / (max_points - 1)
    indices = sorted({int(round(i * step)) for i in range(max_points)})
    return [rows[idx] for idx in indices]


def _serialize_point(row: Any) -> list[Optional[float]]:
    ts = _ensure_utc(row.time).timestamp()
    speed = getattr(row, "speed", None)
    course = getattr(row, "course", None)
    return [
        round(ts, 1),
        round(float(row.latitude), 5),
        round(float(row.longitude), 5),
        round(float(speed), 1) if speed is not None else None,
        round(float(course), 1) if course is not None else None,
    ]


async def fetch_area_vessel_replay(
    db: AsyncSession,
    *,
    lat_min: float,
    lon_min: float,
    lat_max: float,
    lon_max: float,
    start_time: datetime,
    hours: float = 24.0,
    max_vessels: int = DEFAULT_MAX_VESSELS,
    hide_spoofed: bool = False,
    now: Optional[datetime] = None,
) -> VesselReplayResponse:
    """Fetch despiked, compact vessel movement tracks inside a viewport and time window."""
    if hours < MIN_REPLAY_HOURS or hours > MAX_REPLAY_HOURS:
        raise ValueError(f"hours must be between {int(MIN_REPLAY_HOURS)} and {int(MAX_REPLAY_HOURS)} (max 7 days).")

    lat_min, lon_min, lat_max, lon_max = validate_replay_bbox(lat_min, lon_min, lat_max, lon_max)
    max_vessels = max(1, min(int(max_vessels), HARD_MAX_VESSELS))

    utc_now = _ensure_utc(now or datetime.now(timezone.utc))
    utc_start = _ensure_utc(start_time)
    if utc_start > utc_now + timedelta(minutes=5):
        raise ValueError("Start time cannot be in the future. Please choose a past UTC date and time.")
    utc_end = utc_start + timedelta(hours=hours)
    padded_start = utc_start - timedelta(hours=BOUNDARY_PAD_HOURS)
    padded_end = min(utc_end + timedelta(hours=BOUNDARY_PAD_HOURS), utc_now + timedelta(minutes=5))

    if lon_min <= lon_max:
        lon_filter = VesselPosition.longitude.between(lon_min, lon_max)
        vessel_lon_filter = Vessel.last_lon.between(lon_min, lon_max)
    else:
        lon_filter = or_(VesselPosition.longitude >= lon_min, VesselPosition.longitude <= lon_max)
        vessel_lon_filter = or_(Vessel.last_lon >= lon_min, Vessel.last_lon <= lon_max)

    pos_stmt = (
        select(
            VesselPosition.mmsi,
            VesselPosition.time,
            VesselPosition.latitude,
            VesselPosition.longitude,
            VesselPosition.speed,
            VesselPosition.course,
            Vessel.name,
            Vessel.imo,
            Vessel.ship_type,
            Vessel.flag,
            Vessel.dwt,
            Vessel.dwt_source,
            Vessel.operational_state,
        )
        .join(Vessel, Vessel.mmsi == VesselPosition.mmsi)
        .where(
            VesselPosition.time.between(padded_start, padded_end),
            VesselPosition.latitude.between(lat_min, lat_max),
            lon_filter,
            commercial_tanker_filter(Vessel),
        )
        .order_by(VesselPosition.mmsi.asc(), VesselPosition.time.asc())
    )

    pos_rows = (await db.execute(pos_stmt)).all()

    meta_by_mmsi: dict[int, dict[str, Any]] = {}
    points_by_mmsi: dict[int, list[Any]] = {}

    for r in pos_rows:
        if not is_valid_coordinate(r.latitude, r.longitude):
            continue
        mmsi = int(r.mmsi)
        if mmsi not in meta_by_mmsi:
            meta_by_mmsi[mmsi] = {
                "mmsi": mmsi,
                "name": r.name,
                "imo": r.imo,
                "ship_type": r.ship_type,
                "flag": r.flag,
                "dwt": r.dwt,
                "dwt_source": r.dwt_source,
                "operational_state": r.operational_state,
            }
        points_by_mmsi.setdefault(mmsi, []).append(r)

    # If the replay window reaches near "now", append latest Vessel.last_* fixes
    # (vessels table updates every ~60s vs 30m/10km in vessel_positions)
    if utc_end >= utc_now - timedelta(hours=BOUNDARY_PAD_HOURS):
        live_stmt = select(
            Vessel.mmsi,
            Vessel.name,
            Vessel.imo,
            Vessel.ship_type,
            Vessel.flag,
            Vessel.dwt,
            Vessel.dwt_source,
            Vessel.operational_state,
            Vessel.last_seen,
            Vessel.last_lat,
            Vessel.last_lon,
            Vessel.last_speed,
            Vessel.last_course,
        ).where(
            Vessel.last_lat.isnot(None),
            Vessel.last_lon.isnot(None),
            Vessel.last_seen.isnot(None),
            Vessel.last_seen.between(padded_start, padded_end),
            Vessel.last_lat.between(lat_min, lat_max),
            vessel_lon_filter,
            commercial_tanker_filter(Vessel),
        )
        live_rows = (await db.execute(live_stmt)).all()
        for v in live_rows:
            if not is_valid_coordinate(v.last_lat, v.last_lon):
                continue
            mmsi = int(v.mmsi)
            v_time = _ensure_utc(v.last_seen)
            existing = points_by_mmsi.get(mmsi)
            if existing and _ensure_utc(existing[-1].time) >= v_time:
                continue
            if mmsi not in meta_by_mmsi:
                meta_by_mmsi[mmsi] = {
                    "mmsi": mmsi,
                    "name": v.name,
                    "imo": v.imo,
                    "ship_type": v.ship_type,
                    "flag": v.flag,
                    "dwt": v.dwt,
                    "dwt_source": v.dwt_source,
                    "operational_state": v.operational_state,
                }
            points_by_mmsi.setdefault(mmsi, []).append(
                SimpleNamespace(
                    mmsi=mmsi,
                    time=v_time,
                    latitude=v.last_lat,
                    longitude=v.last_lon,
                    speed=v.last_speed,
                    course=v.last_course,
                )
            )

    # Optional GNSS spoofing-sink & impossible-speed filter
    spoofed_points_filtered = 0
    if hide_spoofed and points_by_mmsi:
        spoofed_keys = identify_spoofed_point_keys(points_by_mmsi)
        if spoofed_keys:
            for mmsi, pts in list(points_by_mmsi.items()):
                kept = [p for p in pts if (mmsi, _ensure_utc(p.time).timestamp()) not in spoofed_keys]
                spoofed_points_filtered += len(pts) - len(kept)
                if kept:
                    points_by_mmsi[mmsi] = kept
                else:
                    points_by_mmsi.pop(mmsi, None)

    # Per-vessel despike + boundary trim + downsample
    candidate_tracks: list[tuple[tuple[int, int, int], int, list[Any]]] = []
    for mmsi, raw_rows in points_by_mmsi.items():
        clean_rows, _ = despike_positions(raw_rows)
        trimmed = _trim_padded_track(clean_rows, utc_start, utc_end)
        if not trimmed:
            continue
        sampled = _downsample_track(trimmed, MAX_POINTS_PER_VESSEL)
        # Prioritize moving / multi-point vessels if we have to truncate at max_vessels
        has_motion = 1 if (len(sampled) >= 2 and any((getattr(p, "speed", None) or 0.0) > 1.0 for p in sampled)) else 0
        rank = (has_motion, len(sampled), mmsi)
        candidate_tracks.append((rank, mmsi, sampled))

    candidate_tracks.sort(key=lambda item: item[0], reverse=True)
    truncated = len(candidate_tracks) > max_vessels
    selected = candidate_tracks[:max_vessels]

    # Sanctions lookup for selected vessels
    selected_metas = [meta_by_mmsi[mmsi] for _, mmsi, _ in selected]
    imos = [m["imo"] for m in selected_metas if m.get("imo")]
    mmsis = [m["mmsi"] for m in selected_metas]
    sanctioned_imos: set[int] = set()
    sanctioned_mmsis: set[int] = set()
    if imos or mmsis:
        conds = []
        if imos:
            conds.append(OfacSanctionedVessel.imo.in_(imos))
        if mmsis:
            conds.append(OfacSanctionedVessel.mmsi.in_(mmsis))
        s_rows = (
            await db.execute(
                select(OfacSanctionedVessel.imo, OfacSanctionedVessel.mmsi).where(or_(*conds))
            )
        ).all()
        for s_imo, s_mmsi in s_rows:
            if s_imo:
                sanctioned_imos.add(int(s_imo))
            if s_mmsi:
                sanctioned_mmsis.add(int(s_mmsi))

    tracks: list[VesselReplayTrack] = []
    total_points = 0
    for _, mmsi, pts in selected:
        meta = meta_by_mmsi[mmsi]
        serialized = [_serialize_point(p) for p in pts]
        total_points += len(serialized)
        is_sanctioned = (
            (meta.get("imo") is not None and int(meta["imo"]) in sanctioned_imos)
            or mmsi in sanctioned_mmsis
        )
        tracks.append(
            VesselReplayTrack(
                mmsi=mmsi,
                name=meta.get("name"),
                ship_type=meta.get("ship_type"),
                flag=meta.get("flag"),
                dwt=sourced_dwt(meta.get("dwt"), meta.get("dwt_source")),
                dwt_source=meta.get("dwt_source"),
                operational_state=meta.get("operational_state"),
                is_sanctioned=is_sanctioned,
                points=serialized,
            )
        )

    return VesselReplayResponse(
        start_time=utc_start,
        end_time=utc_end,
        hours=hours,
        bbox={
            "lat_min": lat_min,
            "lon_min": lon_min,
            "lat_max": lat_max,
            "lon_max": lon_max,
        },
        vessel_count=len(tracks),
        total_points=total_points,
        truncated=truncated,
        spoofed_points_filtered=spoofed_points_filtered,
        vessels=tracks,
    )
