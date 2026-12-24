"""Clean the free text a crew types into the AIS destination field."""

from __future__ import annotations

from typing import Optional

from app.services.destination_resolver import NON_PORT_RE, normalize_destination

_MIN_LETTERS = 3


def readable_destination(raw: Optional[str]) -> Optional[str]:
    """The text without padding, or None for noise such as ``@@@@@2`` or ``0MU#6``."""
    text = normalize_destination(raw)
    return text if sum(c.isalpha() for c in text) >= _MIN_LETTERS else None


def is_port_like(text: str) -> bool:
    """False for "FOR ORDERS", "BUNKERING" and similar, which name no place."""
    return NON_PORT_RE.search(text) is None

