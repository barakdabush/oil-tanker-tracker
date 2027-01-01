"""Compare one spot of the map with Copernicus pictures: which passes there were, the picture of one pass,
and where AIS puts each tanker at the moment of that pass. Method: docs/satellite-compare.md."""

from __future__ import annotations

import time
import zlib
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vessel, VesselPosition
from app.schemas.satellite import AreaShip, AreaShipReport
from app.services.sentinel1_sar_detector import _fetch_sar_png
from app.services.satellite_image_limit import count_new_image
from app.services.sts_satellite import (
    AIS_MAX_GAP,
    MISSION_S2,
    SENTINEL2_TRUE_COLOR_EVALSCRIPT,
    cached_search_passes,
    chip_bbox,
    interpolate_position,
    position_in_chip,
)
from app.utils.geo import _ensure_utc, despike_positions, haversine_km
from app.utils.port_zones import commercial_tanker_filter

AREA_RADIUS_KM = 5.0
AREA_IMAGE_PX = 768  # ~13 m per pixel; the satellites themselves see 10 m
SEARCH_DAYS = 30
MAX_LATITUDE = 80.0
# A ship that sails through the picture can have both its reports outside it
REPORT_SEARCH_RADIUS_KM = 40.0
# A ship at anchor swings around its anchor; further apart than this, it sailed between its two reports
STILL_MAX_MOVE_KM = 0.3
# Copernicus can list a pass before it has the image. Ask again after a while; an older pass stays blank
BLANK_IS_FINAL_AFTER = timedelta(days=7)
BLANK_RETRY_SECONDS = 6 * 3600.0

_AREA_IMAGE_CACHE_MAX = 16
_AREA_IMAGE_CACHE: OrderedDict[str, bytes] = OrderedDict()
_blank_images: dict[str, tuple[float, bytes]] = {}  # cache key: (when to ask again, the blank image)

Report = tuple[datetime, float, float]


class AreaSpot(NamedTuple):
    lat: float
    lon: float

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """(min_lon, min_lat, max_lon, max_lat) of the picture."""
        return chip_bbox(self.lat, self.lon, AREA_RADIUS_KM)


def snap_spot(lat: float, lon: float) -> AreaSpot:
    """Round to ~1 km, so that people who choose almost the same spot share one stored picture."""
    return AreaSpot(round(lat, 2), round(lon, 2))


async def find_passes(spot: AreaSpot, now: Optional[datetime] = None) -> list[dict]:
    """Every radar and optical pass over the spot in the last SEARCH_DAYS, oldest first."""
    end = now or datetime.now(timezone.utc)
    key = f"area:{spot.lat}:{spot.lon}"
    # ongoing: a new pass can come in at any time
    return await cached_search_passes(key, spot.lat, spot.lon, end - timedelta(days=SEARCH_DAYS), end, ongoing=True)


def is_blank(png: bytes) -> bool:
    """True when every byte of every pixel is 0, so the satellite saw nothing here.

    Each PNG line is a filter number and then the pixels. Every filter leaves zeros as they are.
    """
    packed, at = b"", 8  # after the PNG signature
    while at < len(png):
        length, kind = int.from_bytes(png[at:at + 4], "big"), png[at + 4:at + 8]
        if kind == b"IHDR" and png[at + 16:at + 21] != b"\x08\x06\x00\x00\x00":
            return False  # not 8-bit RGBA, so zeros can mean something else
        if kind == b"IDAT":
            packed += png[at + 8:at + 8 + length]
        at += length + 12
    width = int.from_bytes(png[16:20], "big")
    lines = bytearray(zlib.decompress(packed))
    del lines[:: 1 + 4 * width]
    return not any(lines)


async def render_image(spot: AreaSpot, satellite_pass: dict) -> Optional[bytes]:
    cache_key = f"area:{satellite_pass['product_id']}:{spot.lat}:{spot.lon}"
    ask_again_at, blank_image = _blank_images.get(cache_key, (0.0, None))
    if blank_image and time.monotonic() < ask_again_at:
        return blank_image
    _blank_images.pop(cache_key, None)

    is_final = datetime.now(timezone.utc) - satellite_pass["acquired_at"] > BLANK_IS_FINAL_AFTER
    is_optical = satellite_pass["mission"] == MISSION_S2
    png = await _fetch_sar_png(
        cache=_AREA_IMAGE_CACHE,
        cache_key=cache_key,
        cache_max=_AREA_IMAGE_CACHE_MAX,
        acquired_at=satellite_pass["acquired_at"],
        bbox=spot.bbox,
        width=AREA_IMAGE_PX,
        height=AREA_IMAGE_PX,
        data_type="sentinel-2-l2a" if is_optical else "sentinel-1-grd",
        evalscript=SENTINEL2_TRUE_COLOR_EVALSCRIPT if is_optical else None,
        count_new_image=count_new_image,
        may_store=lambda image: is_final or not is_blank(image),
    )
    if png and not is_final and is_blank(png):
        _blank_images[cache_key] = (time.monotonic() + BLANK_RETRY_SECONDS, png)
    return png


def _as_report(report: Optional[Report]) -> Optional[AreaShipReport]:
    return AreaShipReport(time=report[0], lat=report[1], lon=report[2]) if report else None


def _certainty(before: Optional[Report], after: Optional[Report]) -> str:
    """still: both reports at one place. moving: near the line between them. one_report: it may have sailed since."""
    if before is None or after is None:
        return "one_report"
    return "still" if haversine_km(*before[1:], *after[1:]) <= STILL_MAX_MOVE_KM else "moving"


def place_ship(ship: Any, rows: list[Any], at: datetime, spot: AreaSpot) -> Optional[AreaShip]:
    """Where AIS puts one ship at the moment of the picture, or None when that is outside the picture."""
    reports: list[Report] = [(_ensure_utc(r.time), r.latitude, r.longitude) for r in despike_positions(rows)[0]]
    before = next((r for r in reversed(reports) if r[0] <= at), None)
    after = next((r for r in reports if r[0] > at), None)
    position = interpolate_position(before, after, at)
    if position is None:
        return None
    x, y = position_in_chip(position["lat"], position["lon"], spot.bbox)
    if not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return AreaShip(
        mmsi=ship.mmsi,
        name=ship.name,
        lat=position["lat"],
        lon=position["lon"],
        certainty=_certainty(before, after),
        minutes_to_nearest_report=position["sample_gap_min"],
        before=_as_report(before),
        after=_as_report(after),
    )


async def ships_at(db: AsyncSession, spot: AreaSpot, at: datetime) -> list[AreaShip]:
    """Every tanker that AIS puts inside the picture at ``at``, each ship once."""
    at = _ensure_utc(at)
    min_lon, min_lat, max_lon, max_lat = chip_bbox(spot.lat, spot.lon, REPORT_SEARCH_RADIUS_KM)
    rows = (
        await db.execute(
            select(
                VesselPosition.mmsi,
                VesselPosition.time,
                VesselPosition.latitude,
                VesselPosition.longitude,
                VesselPosition.speed,
                Vessel.name,
                Vessel.superseded_by_mmsi,
            )
            .join(Vessel, Vessel.mmsi == VesselPosition.mmsi)
            .where(
                VesselPosition.time.between(at - AIS_MAX_GAP, at + AIS_MAX_GAP),
                VesselPosition.latitude.between(min_lat, max_lat),
                VesselPosition.longitude.between(min_lon, max_lon),
                commercial_tanker_filter(Vessel),
            )
            .order_by(VesselPosition.mmsi, VesselPosition.time)
        )
    ).all()
    rows_by_mmsi: dict[int, list[Any]] = {}
    for row in rows:
        rows_by_mmsi.setdefault(row.mmsi, []).append(row)

    placed = {mmsi: place_ship(own[0], own, at, spot) for mmsi, own in rows_by_mmsi.items()}
    return [
        ship
        for mmsi, ship in placed.items()
        # The same ship under its older MMSI, when the newer one is in the picture too
        if ship and not placed.get(rows_by_mmsi[mmsi][0].superseded_by_mmsi)
    ]
