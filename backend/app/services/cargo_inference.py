"""Low-confidence cargo inference from Hormuz transit direction.

When draft is unavailable (most Hormuz-area vessels come from a feed with no
static data), the direction of the last strait transit is the best remaining
signal: tankers leaving the Gulf are overwhelmingly laden, those entering are in
ballast. This never overwrites ``cargo_status``; it is exposed separately.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

HORMUZ_NAME = "Strait of Hormuz"
MAX_TRANSIT_AGE = timedelta(days=14)

_OUTBOUND = {"eastbound", "outbound"}
_INBOUND = {"westbound", "inbound"}


def infer_cargo_from_hormuz_transit(
    direction: Optional[str],
    transit_time: Optional[datetime],
    *,
    now: Optional[datetime] = None,
) -> Optional[tuple[str, str]]:
    """Return ``(cargo, basis)`` or ``None`` when there is no usable signal."""
    if not direction or transit_time is None:
        return None
    now = now or datetime.now(timezone.utc)
    if transit_time.tzinfo is None:
        transit_time = transit_time.replace(tzinfo=timezone.utc)
    if now - transit_time > MAX_TRANSIT_AGE:
        return None
    d = direction.strip().lower()
    if d in _OUTBOUND:
        return "laden", "hormuz_outbound_transit"
    if d in _INBOUND:
        return "ballast", "hormuz_inbound_transit"
    return None
