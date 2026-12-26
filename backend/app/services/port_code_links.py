"""Link destination codes (UN/LOCODE) to our own ports, so that a ship's destination can be counted at a port.

Runs at every start of the worker, so a port that was added later gets its codes too. A code belongs to the
nearest port within `LINK_RADIUS_KM`, apart from the exceptions below.
"""

import logging
import math
from collections import defaultdict
from typing import Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Port, UnlocodePort
from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

LINK_RADIUS_KM = 15.0
_KM_PER_DEGREE = 111.0

# Codes of a port that lie too far from its position (UN/LOCODE positions are rounded). Each was checked by name
CODES_BY_PORT_NAME: dict[str, tuple[str, ...]] = {
    "Sohar": ("OMSOH",),  # 19 km
    "Cayo Arcas": ("MXCAT",),  # "Cayo Arcas Terminal", 60 km
    "Ningbo-Zhoushan": ("CNZOS",),  # Zhoushan, 34 km: inside the berth area we mapped for this port
}
# Near one of our ports, but only a side harbour: the port's own code is not in the dataset, so counting the
# ships to this one would show a false number for the port
CODES_OF_SIDE_HARBOURS = frozenset({"JPNAI"})  # Narashino, near Chiba (JPCHB)

# The dataset has no code for these, so ships on their way to them are unknown
PORTS_WITHOUT_A_CODE = (
    "Ajman", "Bonny", "Chiba", "Escravos", "Forcados", "Luanda", "Maracaibo", "Murmansk", "Sidi Kerir", "Skikda",
)


def nearest_port_id(latitude: float, longitude: float, ports: Iterable) -> Optional[int]:
    """The nearest port within `LINK_RADIUS_KM`. ``ports``: rows with id, latitude and longitude."""
    max_lat = LINK_RADIUS_KM / _KM_PER_DEGREE
    max_lon = max_lat / max(0.05, math.cos(math.radians(latitude)))
    best_id, best_km = None, LINK_RADIUS_KM
    for port in ports:
        if abs(port.latitude - latitude) > max_lat * 1.1 or abs(port.longitude - longitude) > max_lon * 1.1:
            continue
        distance = haversine_km(latitude, longitude, port.latitude, port.longitude)
        if distance < best_km:
            best_id, best_km = port.id, distance
    return best_id


def find_links(codes: Iterable, ports: list) -> dict[str, Optional[int]]:
    """``{code: id of our port, or None}``. ``codes``: rows with locode, latitude and longitude."""
    ids_by_name = {port.name: port.id for port in ports}
    fixed: dict[str, Optional[int]] = {code: None for code in CODES_OF_SIDE_HARBOURS}
    for name, port_codes in CODES_BY_PORT_NAME.items():
        if name in ids_by_name:
            fixed.update(dict.fromkeys(port_codes, ids_by_name[name]))
    return {
        code.locode: fixed[code.locode] if code.locode in fixed
        else nearest_port_id(code.latitude, code.longitude, ports)
        for code in codes
    }


async def link_codes_to_ports(session: AsyncSession) -> int:
    """Store the links that changed. Returns how many."""
    ports = (await session.execute(select(Port.id, Port.name, Port.latitude, Port.longitude))).all()
    codes = (
        await session.execute(
            select(UnlocodePort.locode, UnlocodePort.latitude, UnlocodePort.longitude, UnlocodePort.oil_port_id)
        )
    ).all()
    links = find_links(codes, ports)
    changed: dict[Optional[int], list[str]] = defaultdict(list)
    for code in codes:
        if links[code.locode] != code.oil_port_id:
            changed[links[code.locode]].append(code.locode)
    for port_id, locodes in changed.items():
        await session.execute(
            update(UnlocodePort).where(UnlocodePort.locode.in_(locodes)).values(oil_port_id=port_id)
        )
    await session.commit()
    total = sum(map(len, changed.values()))
    if total:
        logger.info("Linked destination codes to ports: %d changed", total)
    return total
