"""Satellite SAR vessel detection & overpass API endpoints."""

import uuid

from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import Response
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.config import settings
from app.database import get_db
from app.models.satellite import SatelliteDetection, SatelliteScene
from app.schemas import STSEventResponse
from app.schemas.satellite import (
    AreaPassesResponse,
    AreaShipsResponse,
    SatelliteDetectionListResponse,
    SatelliteDetectionResponse,
    SatelliteSceneResponse,
    SatelliteSummaryResponse,
    STSSatellitePass,
    STSSatelliteResponse,
    STSSatelliteVessel,
)
from app.services.sentinel1_sar_detector import (
    TRANSPARENT_1X1_PNG,
    Sentinel1SARDetector,
    fetch_sar_chip_png,
    fetch_sar_overlay_png,
    fetch_sar_tile_png,
    get_cdse_imagery_status,
    tile_intersects_bbox,
)
from app.services import area_satellite, sts_satellite
from app.services.satellite_image_limit import ImageLimitReached
from app.services.sts_meetings import load_joined_event

router = APIRouter()


@router.get("/detections", response_model=SatelliteDetectionListResponse)
async def list_satellite_detections(
    hours: int = Query(336, ge=1, le=2160, description="Lookback window in hours (default 14 days)"),
    source: str = Query(
        "copernicus_s1",
        description="copernicus_s1: our own tanker-sized detections; gfw_sar: ships of any kind, so not shown on the map",
    ),
    chokepoint: Optional[str] = Query(None, description="Filter by chokepoint name"),
    scene_id: Optional[str] = Query(None, description="Filter detections to a specific satellite overpass scene_id"),
    dark_only: bool = Query(False, description="Only return unmatched (dark) vessels"),
    lat_min: Optional[float] = Query(None),
    lon_min: Optional[float] = Query(None),
    lat_max: Optional[float] = Query(None),
    lon_max: Optional[float] = Query(None),
    limit: int = Query(500, ge=1, le=2000),
    db: AsyncSession = Depends(get_db),
):
    """List satellite SAR vessel detections (Sentinel-1 & Global Fishing Watch)."""
    query = select(SatelliteDetection)
    if scene_id:
        query = query.where(SatelliteDetection.scene_id == scene_id)
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        query = query.where(SatelliteDetection.detected_at >= cutoff)

    query = query.where(SatelliteDetection.source == source)
    if chokepoint:
        query = query.where(SatelliteDetection.chokepoint_name == chokepoint)
    if dark_only:
        query = query.where(SatelliteDetection.is_dark.is_(True))
    if None not in (lat_min, lon_min, lat_max, lon_max):
        query = query.where(
            SatelliteDetection.latitude.between(lat_min, lat_max),
            SatelliteDetection.longitude.between(lon_min, lon_max),
        )

    base_sub = query.subquery()
    total = (await db.execute(select(func.count()).select_from(base_sub))).scalar() or 0
    dark_total = (
        await db.execute(
            select(func.count()).select_from(base_sub).where(base_sub.c.is_dark.is_(True))
        )
    ).scalar() or 0

    rows = (
        await db.execute(
            query.order_by(desc(SatelliteDetection.detected_at)).limit(limit)
        )
    ).scalars().all()

    return SatelliteDetectionListResponse(
        detections=[SatelliteDetectionResponse.model_validate(r) for r in rows],
        total=total,
        dark_total=dark_total,
        matched_total=max(total - dark_total, 0),
    )


@router.get("/scenes", response_model=list[SatelliteSceneResponse])
async def list_satellite_scenes(
    chokepoint: Optional[str] = Query("Strait of Hormuz"),
    status: Optional[str] = Query(None, description="Filter by scene status, e.g. processed"),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List recent Copernicus Sentinel-1 satellite overpasses."""
    query = select(SatelliteScene)
    if chokepoint:
        query = query.where(SatelliteScene.chokepoint_name == chokepoint)
    if status:
        query = query.where(SatelliteScene.status == status)
    rows = (
        await db.execute(query.order_by(desc(SatelliteScene.acquired_at)).limit(limit))
    ).scalars().all()
    return [SatelliteSceneResponse.model_validate(r) for r in rows]


@router.get("/summary", response_model=SatelliteSummaryResponse)
async def get_satellite_summary(
    hours: int = Query(336, ge=1, le=2160),
    chokepoint: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Summary of satellite SAR detections, latest Sentinel-1 pass, and configured sources."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    conds = [SatelliteDetection.detected_at >= cutoff]
    if chokepoint:
        conds.append(SatelliteDetection.chokepoint_name == chokepoint)

    source_rows = (
        await db.execute(
            select(SatelliteDetection.source, func.count())
            .where(*conds)
            .group_by(SatelliteDetection.source)
        )
    ).all()
    by_source = {src: int(cnt) for src, cnt in source_rows}
    total = sum(by_source.values())

    dark = (
        await db.execute(
            select(func.count())
            .select_from(SatelliteDetection)
            .where(*conds, SatelliteDetection.is_dark.is_(True))
        )
    ).scalar() or 0

    latest_scene_row = (
        await db.execute(
            select(SatelliteScene).order_by(desc(SatelliteScene.acquired_at)).limit(1)
        )
    ).scalar_one_or_none()

    imagery_status = get_cdse_imagery_status()

    return SatelliteSummaryResponse(
        total_detections=total,
        dark_detections=int(dark),
        matched_detections=max(total - int(dark), 0),
        by_source=by_source,
        latest_scene=(
            SatelliteSceneResponse.model_validate(latest_scene_row) if latest_scene_row else None
        ),
        sources_configured={
            "hormuz_now": bool(settings.HORMUZ_NOW_ENABLED),
            "copernicus_s1_catalog": bool(settings.SENTINEL1_ENABLED),
            "copernicus_s1_process": bool(
                settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET
            ),
            "gfw_sar": bool(settings.GFW_SAR_ENABLED and settings.GFW_API_TOKEN),
        },
        imagery_available=bool(imagery_status["available"]),
        imagery_unavailable_reason=(
            str(imagery_status["reason"]) if imagery_status["reason"] is not None else None
        ),
    )


@router.get("/overlay")
async def get_satellite_overlay(
    scene_id: str = Query(..., description="Sentinel-1 scene_id to render as RGBA PNG overlay"),
    db: AsyncSession = Depends(get_db),
):
    """Render and return an RGBA PNG SAR radar backscatter overlay for a Sentinel-1 overpass."""
    scene = await db.get(SatelliteScene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Satellite scene not found")

    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    try:
        png_bytes = await fetch_sar_overlay_png(scene.scene_id, scene.acquired_at)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Copernicus SAR overlay: {exc}") from exc

    if not png_bytes:
        raise HTTPException(status_code=503, detail="Copernicus SAR overlay unavailable")

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/tile/{z}/{x}/{y}.png")
async def get_satellite_tile(
    z: int = Path(..., ge=6, le=14, description="Slippy map tile zoom level (6-14)"),
    x: int = Path(..., ge=0, description="Slippy map tile X coordinate"),
    y: int = Path(..., ge=0, description="Slippy map tile Y coordinate"),
    scene_id: str = Query(..., description="Sentinel-1 scene_id to render as high-res SAR tile"),
    db: AsyncSession = Depends(get_db),
):
    """Render a high-resolution orthorectified Sentinel-1 SAR RGBA PNG slippy tile."""
    max_coord = 1 << z
    if x >= max_coord or y >= max_coord:
        raise HTTPException(status_code=400, detail="Tile coordinates out of range for zoom level")

    if not tile_intersects_bbox(z, x, y):
        return Response(
            content=TRANSPARENT_1X1_PNG,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    scene = await db.get(SatelliteScene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Satellite scene not found")

    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    try:
        png_bytes = await fetch_sar_tile_png(scene.scene_id, scene.acquired_at, z=z, x=x, y=y)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Copernicus SAR tile: {exc}") from exc

    if not png_bytes:
        raise HTTPException(status_code=503, detail="Copernicus SAR tile unavailable")

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/chip")
async def get_satellite_chip(
    scene_id: str = Query(..., description="Sentinel-1 scene_id"),
    lat: float = Query(..., ge=-90.0, le=90.0, description="Target latitude"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Target longitude"),
    radius_km: float = Query(2.0, ge=0.5, le=10.0, description="Half-width of zoomed radar chip in km"),
    db: AsyncSession = Depends(get_db),
):
    """Render a native-resolution (~15 m/px) zoomed Sentinel-1 SAR verification chip centered on a target."""
    scene = await db.get(SatelliteScene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Satellite scene not found")

    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    try:
        png_bytes = await fetch_sar_chip_png(
            scene.scene_id,
            scene.acquired_at,
            lat=lat,
            lon=lon,
            radius_km=radius_km,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Copernicus SAR chip: {exc}") from exc

    if not png_bytes:
        raise HTTPException(status_code=503, detail="Copernicus SAR chip unavailable")

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/reprocess", dependencies=[Depends(require_debug_token)])
async def reprocess_satellite_scenes(
    scene_id: Optional[str] = Query(None, description="Optional specific Sentinel-1 scene_id to reprocess"),
    days: int = Query(14, ge=1, le=60, description="Lookback window when scene_id is omitted"),
    limit: int = Query(6, ge=1, le=20, description="Max scenes to reprocess when scene_id is omitted"),
):
    """Re-run Sentinel-1 SAR detection on an explicit scene or recent Hormuz overpasses.

    Each run spends Copernicus quota, so it needs ADMIN_DEBUG_TOKEN
    (``Authorization: Bearer <token>`` or ``X-Debug-Token``).
    """
    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    result = await Sentinel1SARDetector().reprocess_scenes(scene_id=scene_id, days=days, limit=limit)
    if scene_id and result.get("error") == "scene_not_found":
        raise HTTPException(status_code=404, detail="Satellite scene not found")
    return result




# ─── STS transfer satellite verification ───────────────────────────────────────


async def _load_sts_event(db: AsyncSession, event_id: str) -> STSEventResponse:
    try:
        event_uuid = uuid.UUID(event_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="STS event not found") from exc
    event = await load_joined_event(db, event_uuid)
    if event is None:
        raise HTTPException(status_code=404, detail="STS event not found")
    return event


def _sts_window(event: STSEventResponse) -> tuple[datetime, datetime, bool]:
    start = event.start_time
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    ongoing = event.end_time is None
    end = datetime.now(timezone.utc) if ongoing else event.end_time
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return start, end, ongoing


async def _sts_search_location(db: AsyncSession, event: STSEventResponse, start: datetime) -> tuple[float, float]:
    if event.lat is not None and event.lon is not None:
        return float(event.lat), float(event.lon)
    for mmsi in (event.vessel_a_mmsi, event.vessel_b_mmsi):
        pos = await sts_satellite.ais_position_at(db, mmsi, start)
        if pos is not None:
            return pos["lat"], pos["lon"]
    raise HTTPException(status_code=422, detail="STS event has no known location")


async def _build_sts_pass(
    db: AsyncSession, event: STSEventResponse, start: datetime, end: datetime, raw: dict, radius_km: float
) -> Optional[STSSatellitePass]:
    acquired = raw["acquired_at"]
    relation = raw.get("relation", "during")
    if relation == "before":
        outside_min: Optional[float] = round((start - acquired).total_seconds() / 60.0, 1)
    elif relation == "after":
        outside_min = round((acquired - end).total_seconds() / 60.0, 1)
    else:
        outside_min = None
    pos_a = await sts_satellite.ais_position_at(db, event.vessel_a_mmsi, acquired)
    pos_b = await sts_satellite.ais_position_at(db, event.vessel_b_mmsi, acquired)
    center = sts_satellite.chip_center(event.lat, event.lon, [pos_a, pos_b])
    if center is None:
        return None
    bbox = sts_satellite.chip_bbox(center[0], center[1], radius_km)
    vessels: list[STSSatelliteVessel] = []
    for role, mmsi, pos in (("a", event.vessel_a_mmsi, pos_a), ("b", event.vessel_b_mmsi, pos_b)):
        if pos is None:
            continue
        x, y = sts_satellite.position_in_chip(pos["lat"], pos["lon"], bbox)
        vessels.append(
            STSSatelliteVessel(
                mmsi=mmsi,
                role=role,
                lat=pos["lat"],
                lon=pos["lon"],
                x_frac=round(x, 4),
                y_frac=round(y, 4),
                sample_gap_min=pos["sample_gap_min"],
                interpolated=pos["interpolated"],
            )
        )
    return STSSatellitePass(
        product_id=raw["product_id"],
        mission=raw["mission"],
        satellite=raw["satellite"],
        acquired_at=acquired,
        cloud_cover=raw.get("cloud_cover"),
        relation=relation,
        in_window=relation == "during",
        minutes_outside_window=outside_min,
        minutes_after_start=round((acquired - start).total_seconds() / 60.0, 1),
        center_lat=center[0],
        center_lon=center[1],
        radius_km=radius_km,
        vessels=vessels,
    )


async def _sts_raw_passes(
    db: AsyncSession, event: STSEventResponse, include_nearby: bool = False, nearby_days: int = 0
) -> tuple[datetime, datetime, bool, list[dict]]:
    start, end, ongoing = _sts_window(event)
    lat, lon = await _sts_search_location(db, event, start)
    cache_key = f"{event.id}:{start.isoformat()}:{'ongoing' if ongoing else end.isoformat()}:{lat:.4f}:{lon:.4f}"
    raw = list(await sts_satellite.cached_search_passes(cache_key, lat, lon, start, end, ongoing))
    if include_nearby:
        raw.extend(
            await sts_satellite.cached_search_nearby_passes(
                cache_key, lat, lon, start, end, ongoing, nearby_days
            )
        )
        raw.sort(key=lambda r: r["acquired_at"])
    return start, end, ongoing, raw


_INCLUDE_NEARBY_Q = Query(
    False,
    description="Also return the nearest pass of each satellite just before the start and just "
    "after the end of the STS window (context only, not taken during the transfer)",
)
_NEARBY_DAYS_Q = Query(
    sts_satellite.NEARBY_DEFAULT_DAYS,
    ge=1,
    le=sts_satellite.NEARBY_MAX_DAYS,
    description="How many days before/after the window to look for the nearest pass",
)


@router.get("/sts/{event_id}/passes", response_model=STSSatelliteResponse)
async def list_sts_satellite_passes(
    event_id: str = Path(..., description="STS event id"),
    radius_km: float = Query(sts_satellite.DEFAULT_CHIP_RADIUS_KM, ge=0.5, le=5.0),
    include_nearby: bool = _INCLUDE_NEARBY_Q,
    nearby_days: int = _NEARBY_DAYS_Q,
    db: AsyncSession = Depends(get_db),
):
    """Sentinel-1 radar and Sentinel-2 optical passes over an STS transfer during its time window.

    By default only acquisitions between the event's start and end (or now, while
    ongoing) are returned, so every image is evidence from the transfer itself. With
    ``include_nearby`` the nearest passes outside the window are added, marked with
    ``in_window: false``.
    """
    event = await _load_sts_event(db, event_id)
    start, end, ongoing = _sts_window(event)
    imagery_status = get_cdse_imagery_status()
    base = dict(
        event_id=str(event.id),
        window_start=start,
        window_end=end,
        ongoing=ongoing,
        nearby_days=nearby_days if include_nearby else None,
        imagery_available=bool(imagery_status["available"]),
        imagery_unavailable_reason=(
            str(imagery_status["reason"]) if imagery_status["reason"] is not None else None
        ),
    )
    try:
        start, end, ongoing, raw = await _sts_raw_passes(db, event, include_nearby, nearby_days)
    except httpx.HTTPError as exc:
        return STSSatelliteResponse(**base, passes=[], catalog_error=f"Copernicus catalogue unavailable ({type(exc).__name__})")

    passes = []
    for item in raw:
        built = await _build_sts_pass(db, event, start, end, item, radius_km)
        if built is not None:
            passes.append(built)
    return STSSatelliteResponse(**base, passes=passes)


@router.get("/sts/{event_id}/image")
async def get_sts_satellite_image(
    event_id: str = Path(..., description="STS event id"),
    product_id: str = Query(..., description="product_id from /sts/{event_id}/passes"),
    radius_km: float = Query(sts_satellite.DEFAULT_CHIP_RADIUS_KM, ge=0.5, le=5.0),
    include_nearby: bool = _INCLUDE_NEARBY_Q,
    nearby_days: int = _NEARBY_DAYS_Q,
    db: AsyncSession = Depends(get_db),
):
    """Render a PNG chip of one satellite pass, centred on the transfer.

    The product must be one of the event's own passes, which guarantees the image was
    taken during the STS window. A nearest before/after pass is only rendered when
    ``include_nearby`` is passed explicitly.
    """
    event = await _load_sts_event(db, event_id)
    try:
        start, end, _ongoing, raw = await _sts_raw_passes(db, event, include_nearby, nearby_days)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Copernicus catalogue unavailable") from exc

    match = next((p for p in raw if p["product_id"] == product_id), None)
    if match is None:
        raise HTTPException(
            status_code=404,
            detail=(
                "No such satellite pass for this STS event"
                + ("" if include_nearby else " inside its time window")
            ),
        )

    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    built = await _build_sts_pass(db, event, start, end, match, radius_km)
    if built is None:
        raise HTTPException(status_code=422, detail="STS event has no known location")

    try:
        png_bytes = await sts_satellite.fetch_sts_chip_png(
            match, built.center_lat, built.center_lon, radius_km
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch satellite image: {exc}") from exc
    if not png_bytes:
        raise HTTPException(status_code=503, detail="Satellite image unavailable")

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# ─── Compare one spot of the map with satellite pictures ───────────────────────


def _area_spot(
    lat: float = Query(..., ge=-area_satellite.MAX_LATITUDE, le=area_satellite.MAX_LATITUDE),
    lon: float = Query(..., ge=-179.9, le=179.9),
) -> area_satellite.AreaSpot:
    return area_satellite.snap_spot(lat, lon)


@router.get("/area/passes", response_model=AreaPassesResponse)
async def list_area_passes(spot: area_satellite.AreaSpot = Depends(_area_spot)):
    """Radar and optical passes over one spot in the last 30 days. Spends no Copernicus quota."""
    now = datetime.now(timezone.utc)
    imagery_status = get_cdse_imagery_status()
    west, south, east, north = spot.bbox
    passes, catalog_error = [], None
    try:
        passes = await area_satellite.find_passes(spot, now)
    except httpx.HTTPError as exc:
        catalog_error = f"Copernicus catalogue unavailable ({type(exc).__name__})"
    return AreaPassesResponse(
        lat=spot.lat,
        lon=spot.lon,
        bounds=(south, west, north, east),
        searched_from=now - timedelta(days=area_satellite.SEARCH_DAYS),
        searched_until=now,
        passes=passes,
        imagery_available=bool(imagery_status["available"]),
        imagery_unavailable_reason=imagery_status["reason"],
        catalog_error=catalog_error,
    )


@router.get("/area/image")
async def get_area_image(
    product_id: str = Query(..., description="product_id from /area/passes"),
    spot: area_satellite.AreaSpot = Depends(_area_spot),
):
    """PNG of one pass over the spot, exactly as large as ``bounds`` of /area/passes."""
    try:
        passes = await area_satellite.find_passes(spot)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Copernicus catalogue unavailable") from exc
    chosen = next((p for p in passes if p["product_id"] == product_id), None)
    if chosen is None:
        raise HTTPException(status_code=404, detail="No such satellite pass over this spot")
    try:
        png_bytes = await area_satellite.render_image(spot, chosen)
    except ImageLimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Copernicus could not make this image") from exc
    if not png_bytes:
        raise HTTPException(status_code=503, detail="Satellite image unavailable")
    # The browser must not keep a blank image either: the real one may still come
    keep = "no-store" if area_satellite.is_blank(png_bytes) else "public, max-age=86400"
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": keep})


@router.get("/area/ships", response_model=AreaShipsResponse)
async def list_area_ships(
    acquired_at: datetime = Query(..., description="Moment of the satellite picture (UTC)"),
    spot: area_satellite.AreaSpot = Depends(_area_spot),
    db: AsyncSession = Depends(get_db),
):
    """Where AIS puts each tanker inside the picture at the moment it was taken."""
    return AreaShipsResponse(acquired_at=acquired_at, ships=await area_satellite.ships_at(db, spot, acquired_at))
