"""A series with a value per day starts at midnight UTC. Otherwise its first day is always too low."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

from app.api import alerts, analytics
from app.services import sts_classification, sts_event_filter
from app.utils.utc_days import start_of_day


def test_start_of_day():
    assert start_of_day(datetime(2026, 12, 27, 8, 50, tzinfo=timezone.utc), 10) == datetime(2026, 12, 17, tzinfo=timezone.utc)
    # 0:30 in Berlin is still the day before in UTC
    berlin = datetime(2026, 12, 27, 0, 30, tzinfo=timezone(timedelta(hours=1)))
    assert start_of_day(berlin, 0) == datetime(2026, 12, 26, tzinfo=timezone.utc)


def _is_midnight_utc(moment: datetime) -> bool:
    return moment == start_of_day(moment, 0)


async def test_cargo_per_day_starts_at_midnight():
    db = MagicMock(execute=AsyncMock(return_value=MagicMock(all=lambda: [])))
    await analytics.get_volume_over_time(days=10, db=db)
    times = [value for value in db.execute.await_args.args[0].compile().params.values() if isinstance(value, datetime)]
    assert len(times) == 1 and _is_midnight_utc(times[0])


async def test_transfers_for_the_daily_chart_start_at_midnight(monkeypatch):
    load = AsyncMock(return_value=[])
    monkeypatch.setattr(sts_event_filter, "load_valid_sts_events", load)
    monkeypatch.setattr(sts_classification, "add_event_types", AsyncMock(return_value=[]))
    await alerts.list_sts_events(status=None, days=30, limit=200, deduplicate=True, db=None)
    assert _is_midnight_utc(load.await_args.kwargs["start"])
