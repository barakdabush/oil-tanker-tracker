"""Per-position voyage profile: speed, draft, distance to destination and a derived state.

The state is *derived purely from geometry* (not from the stored operational_state):
inside a port's berth polygon (or within the berth radius when a port has no polygon)
-> ``at_port``; inside the anchorage polygon / anchorage radius -> ``anchorage``;
otherwise by distance to the destination port -> ``approaching`` / ``in_transit``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.utils.cargo import is_draft_physically_valid
from app.utils.geo import haversine_km
from app.utils.port_zones import ParsedZone, point_in_zone

AT_PORT_RADIUS_KM = 5.0
ANCHORAGE_RADIUS_KM = 25.0
APPROACH_RADIUS_KM = 150.0
KM_PER_NM = 1.852
# Cheap prefilter: ~0.5 deg latitude ~ 55 km, so only ports inside this box get a real distance check.
_PREFILTER_DEG = 0.6

STATES = ("at_port", "anchorage", "approaching", "in_transit")


@dataclass(frozen=True)
class PortGeometry:
    id: int
    name: str
    lat: float
    lon: float
    berth_zone: Optional[ParsedZone] = None
    anchorage_zone: Optional[ParsedZone] = None


def classify_point(
    lat: float,
    lon: float,
    ports: Iterable[PortGeometry],
    dest_distance_km: Optional[float],
) -> tuple[str, Optional[str]]:
    """Return (state, port_name) for a position."""
    anchorage_hit: Optional[str] = None
    anchorage_dist = float("inf")
    for p in ports:
        if abs(p.lat - lat) > _PREFILTER_DEG * 2 or abs(p.lon - lon) > _PREFILTER_DEG * 4:
            # Polygons can extend beyond the prefilter, but only for very large zones.
            if not (
                (p.berth_zone and point_in_zone(lon, lat, p.berth_zone))
                or (p.anchorage_zone and point_in_zone(lon, lat, p.anchorage_zone))
            ):
                continue
        if p.berth_zone and point_in_zone(lon, lat, p.berth_zone):
            return "at_port", p.name
        d = haversine_km(lat, lon, p.lat, p.lon)
        if not p.berth_zone and d <= AT_PORT_RADIUS_KM:
            return "at_port", p.name
        in_anch = (p.anchorage_zone and point_in_zone(lon, lat, p.anchorage_zone)) or (
            not p.anchorage_zone and d <= ANCHORAGE_RADIUS_KM
        )
        if in_anch and d < anchorage_dist:
            anchorage_hit, anchorage_dist = p.name, d
    if anchorage_hit is not None:
        return "anchorage", anchorage_hit
    if dest_distance_km is not None and dest_distance_km <= APPROACH_RADIUS_KM:
        return "approaching", None
    return "in_transit", None


def build_profile(
    positions: Iterable[Any],
    ports: list[PortGeometry],
    dest_lat: Optional[float],
    dest_lon: Optional[float],
    length_m: Optional[float] = None,
) -> list[dict]:
    """One row per position. A draft that a hull of ``length_m`` cannot have is unknown."""
    rows = []
    for r in positions:
        dist_km = (
            haversine_km(r.latitude, r.longitude, dest_lat, dest_lon)
            if dest_lat is not None and dest_lon is not None
            else None
        )
        state, port_name = classify_point(r.latitude, r.longitude, ports, dist_km)
        rows.append(
            {
                "time": r.time,
                "speed_knots": r.speed,
                "draft_m": r.draft if is_draft_physically_valid(r.draft, length_m) else None,
                "distance_to_dest_nm": round(dist_km / KM_PER_NM, 1) if dist_km is not None else None,
                "state": state,
                "port_name": port_name,
            }
        )
    return rows
