"""Satellite SAR vessel detection & overpass API endpoints."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import Response
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.satellite import SatelliteDetection, SatelliteScene
from app.schemas.satellite import (
    SatelliteDetectionListResponse,
    SatelliteDetectionResponse,
    SatelliteSceneResponse,
    SatelliteSummaryResponse,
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

router = APIRouter()


@router.get("/detections", response_model=SatelliteDetectionListResponse)
async def list_satellite_detections(
    hours: int = Query(336, ge=1, le=2160, description="Lookback window in hours (default 14 days)"),
    source: Optional[str] = Query(None, description="Filter by source: copernicus_s1, gfw_sar"),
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

    if source:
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


@router.post("/reprocess")
async def reprocess_satellite_scenes(
    scene_id: Optional[str] = Query(None, description="Optional specific Sentinel-1 scene_id to reprocess"),
    days: int = Query(14, ge=1, le=60, description="Lookback window when scene_id is omitted"),
    limit: int = Query(6, ge=1, le=20, description="Max scenes to reprocess when scene_id is omitted"),
):
    """Re-run Sentinel-1 SAR detection on an explicit scene or recent Hormuz overpasses."""
    if not (settings.SENTINEL1_ENABLED and settings.CDSE_CLIENT_ID and settings.CDSE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Copernicus CDSE credentials not configured")

    result = await Sentinel1SARDetector().reprocess_scenes(scene_id=scene_id, days=days, limit=limit)
    if scene_id and result.get("error") == "scene_not_found":
        raise HTTPException(status_code=404, detail="Satellite scene not found")
    return result


