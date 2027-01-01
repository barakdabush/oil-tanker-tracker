"""Pydantic schemas for satellite SAR vessel detections and scenes."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel


class SatelliteDetectionResponse(BaseModel):
    id: UUID
    source: str
    scene_id: Optional[str] = None
    detected_at: datetime
    latitude: float
    longitude: float
    chokepoint_name: Optional[str] = None
    estimated_length_m: Optional[float] = None
    radar_strength_db: Optional[float] = None
    confidence: Optional[float] = None
    is_dark: bool
    matched_mmsi: Optional[int] = None
    matched_vessel_name: Optional[str] = None
    match_distance_km: Optional[float] = None
    detection_count: int = 1

    class Config:
        from_attributes = True


class SatelliteDetectionListResponse(BaseModel):
    detections: list[SatelliteDetectionResponse]
    total: int
    dark_total: int
    matched_total: int


class SatelliteSceneResponse(BaseModel):
    scene_id: str
    satellite: str
    chokepoint_name: str
    acquired_at: datetime
    status: str
    detections_count: int
    dark_detections_count: int
    processed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class SatelliteSummaryResponse(BaseModel):
    total_detections: int
    dark_detections: int
    matched_detections: int
    by_source: dict[str, int]
    latest_scene: Optional[SatelliteSceneResponse] = None
    sources_configured: dict[str, bool]
    imagery_available: bool = True
    imagery_unavailable_reason: Optional[str] = None


class STSSatelliteVessel(BaseModel):
    """Where AIS places one STS vessel at the satellite acquisition time."""

    mmsi: int
    role: str  # "a" or "b"
    lat: float
    lon: float
    x_frac: float  # 0 = left edge of the chip, 1 = right edge
    y_frac: float  # 0 = top edge of the chip, 1 = bottom edge
    sample_gap_min: float  # minutes between the overpass and the nearest AIS sample
    interpolated: bool


class STSSatellitePass(BaseModel):
    product_id: str
    mission: str  # "sentinel-1" (radar) or "sentinel-2" (optical)
    satellite: str
    acquired_at: datetime
    cloud_cover: Optional[float] = None
    # "during" = taken inside the STS window (evidence); "before"/"after" = nearest pass
    # outside it, returned only with include_nearby=true (context, not proof).
    relation: str = "during"
    in_window: bool = True
    minutes_after_start: float
    minutes_outside_window: Optional[float] = None  # >0 for before/after passes
    center_lat: float
    center_lon: float
    radius_km: float
    vessels: list[STSSatelliteVessel] = []


class STSSatelliteResponse(BaseModel):
    event_id: str
    window_start: datetime
    window_end: datetime
    ongoing: bool
    passes: list[STSSatellitePass] = []
    nearby_days: Optional[int] = None  # set when nearby passes were requested
    imagery_available: bool
    imagery_unavailable_reason: Optional[str] = None
    catalog_error: Optional[str] = None


class AreaPass(BaseModel):
    product_id: str
    mission: str  # "sentinel-1" (radar) or "sentinel-2" (optical)
    satellite: str
    acquired_at: datetime
    cloud_cover: Optional[float] = None  # of the whole 100 km tile, not of this spot


class AreaPassesResponse(BaseModel):
    """Copernicus passes over one spot of the map, oldest first."""

    lat: float
    lon: float
    bounds: tuple[float, float, float, float]  # south, west, north, east of every picture
    searched_from: datetime
    searched_until: datetime
    passes: list[AreaPass] = []
    imagery_available: bool
    imagery_unavailable_reason: Optional[str] = None
    catalog_error: Optional[str] = None


class AreaShipReport(BaseModel):
    time: datetime
    lat: float
    lon: float


class AreaShip(BaseModel):
    """Where AIS puts one tanker at the moment of a satellite picture."""

    mmsi: int
    name: Optional[str] = None
    lat: float
    lon: float
    certainty: str  # still | moving | one_report (app/services/area_satellite.py)
    minutes_to_nearest_report: float
    before: Optional[AreaShipReport] = None
    after: Optional[AreaShipReport] = None


class AreaShipsResponse(BaseModel):
    acquired_at: datetime
    ships: list[AreaShip]
