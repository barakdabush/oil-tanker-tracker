"""Which ship can be floating storage, and where: one rule for the ships now and for past days (docs/fleet-movement.md).

How long it must lie there, and loaded, is in `app/utils/port_clock.py`.
"""

from collections import defaultdict
from functools import lru_cache
from typing import Optional

from app.services.destination_resolver import load_ports_from_file
from app.services.vessel_cargo import is_gas_carrier
from app.utils.cargo import estimate_dwt_from_dimensions
from app.utils.geo import haversine_km

# Smaller tankers that lie still for a week mostly wait for a berth, or deliver fuel in a port
MIN_DWT = 60_000.0
# Real storage ships off Singapore lie 9 to 15 km from a port of the list, whose places are 1 to 2 km accurate
IN_PORT_KM = 5.0


@lru_cache(maxsize=1)
def _ports_per_degree() -> dict[tuple[int, int], list[tuple[float, float]]]:
    """The places of all sea and river ports of UN/LOCODE. Without anchorages: storage ships lie there."""
    ports = defaultdict(list)
    for port in load_ports_from_file():
        if not port.is_anchorage:
            ports[int(port.latitude // 1), int(port.longitude // 1)].append((port.latitude, port.longitude))
    return dict(ports)


def _is_in_port(latitude: float, longitude: float) -> bool:
    row, column = int(latitude // 1), int(longitude // 1)
    return any(
        haversine_km(latitude, longitude, *place) <= IN_PORT_KM
        for near_row in (row - 1, row, row + 1)
        for near_column in (column - 1, column, column + 1)
        for place in _ports_per_degree().get((near_row, near_column), ())
    )


def can_store_oil(vessel) -> bool:
    """A large oil tanker. Its size is estimated from the hull when no deadweight is known."""
    dwt = vessel.dwt or estimate_dwt_from_dimensions(vessel.length, vessel.beam)
    return dwt is not None and dwt >= MIN_DWT and not is_gas_carrier(vessel)


def is_storage_place(latitude: Optional[float], longitude: Optional[float]) -> bool:
    """Outside every port. False when the place is unknown."""
    return latitude is not None and longitude is not None and not _is_in_port(latitude, longitude)
