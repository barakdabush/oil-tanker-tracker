"""Which silent ships may have turned their AIS off. The one rule for every count and list called dark.

The detector calls a silence "dark" whenever we would normally hear the ship (``classify_silence``). That also
holds for a ship that went silent at a berth, at anchor or for a reason that we do not know, and those are no
sign of hiding. Only a ship that went silent while it sailed through waters where we hear ships is possibly dark.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import and_, func, or_

DARK_STATUSES = ("dark", "extended_dark")
SUSPICIOUS_REASONS = ("silent_inside_coverage",)


def is_possibly_dark(status: Optional[str], silence_reason: Optional[str]) -> bool:
    return status in DARK_STATUSES and silence_reason in SUSPICIOUS_REASONS


def possibly_dark(gap: Any):
    """The same rule as an SQLAlchemy predicate. False, not NULL, for a gap without a reason or a ship without a gap."""
    return func.coalesce(and_(gap.status.in_(DARK_STATUSES), gap.silence_reason.in_(SUSPICIOUS_REASONS)), False)


def was_possibly_dark(gap: Any):
    """Also after the ship came back: a gap keeps the last reason that it was given."""
    return or_(possibly_dark(gap), and_(gap.status == "resolved", gap.silence_reason.in_(SUSPICIOUS_REASONS)))


def silent_for_unclear_reason(gap: Any):
    """Silent in port, at anchor or for a reason that we do not know."""
    return and_(func.coalesce(gap.status.in_(DARK_STATUSES), False), ~possibly_dark(gap))
