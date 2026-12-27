"""Windows of whole UTC days, for every series with a value per day."""

from datetime import datetime, timedelta, timezone


def start_of_day(now: datetime, days_ago: int) -> datetime:
    """Midnight UTC, ``days_ago`` days before today. ``now`` minus some days would cut the first day short, which looks low."""
    midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days=days_ago)
