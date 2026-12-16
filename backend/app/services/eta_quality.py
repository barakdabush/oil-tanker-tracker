"""Decide which ETA a vessel should display: the AIS-reported one or the computed one.

AIS Type 5 ETAs are typed in by the crew and are often left over from a previous
voyage. The raw value stays available as ``eta``; ``effective_eta`` is what
consumers should show.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

# A reported ETA this far in the past is treated as untrustworthy when the vessel is
# still not at its destination.
PAST_ETA_TOLERANCE = timedelta(hours=6)
# Any ETA further out than this is a typo / next-year rollover, not a real arrival.
MAX_FUTURE_ETA = timedelta(days=120)

STALE_STATUSES = {"stale_eta"}


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def effective_eta(
    reported_eta: Optional[datetime],
    calculated_eta: Optional[datetime],
    schedule_status: Optional[str],
    *,
    now: Optional[datetime] = None,
) -> tuple[Optional[datetime], str, bool]:
    """Return ``(eta, source, reported_is_stale)``.

    ``source`` is ``reported``, ``calculated`` or ``none``.
    """
    now = _utc(now) or datetime.now(timezone.utc)
    reported = _utc(reported_eta)
    calculated = _utc(calculated_eta)

    stale = False
    if reported is not None:
        if schedule_status in STALE_STATUSES:
            stale = True
        elif reported < now - PAST_ETA_TOLERANCE and schedule_status != "arrived":
            stale = True
        elif reported > now + MAX_FUTURE_ETA:
            stale = True
    if schedule_status == "arrived":
        # Arrived vessels keep an old ETA that is simply history, not a stale claim.
        return reported, ("reported" if reported else "none"), False

    if reported is not None and not stale:
        return reported, "reported", False
    if calculated is not None:
        return calculated, "calculated", stale
    return None, "none", stale
