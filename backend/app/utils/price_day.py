"""Which day a Yahoo price belongs to, shared by every job that stores daily prices."""

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
# Futures trade from 18:00 to 17:00 New York time, and the evening already belongs to the next day
_FUTURES_EVENING = timedelta(hours=6)


def price_day(symbol: str, timestamp: float, chart: dict[str, Any]) -> Optional[date]:
    """The trading day of a bar or a live quote in a Yahoo ``chart``, or None if it is no price of a day to store.

    Yahoo adds the live quote to the daily bars. On Sunday evening trading starts again, and that quote was stored
    as the close of Sunday. On other evenings it stood in for the close of the day that had just ended.
    """
    at = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    if symbol.endswith("=F"):
        day = (at.astimezone(NEW_YORK) + _FUTURES_EVENING).date()
        if day > at.date():
            return None
    else:
        # A day that starts at midnight in London starts the day before in UTC for half of the year
        day = at.astimezone(ZoneInfo((chart.get("meta") or {}).get("exchangeTimezoneName") or "UTC")).date()
    return day if day.weekday() < 5 else None
