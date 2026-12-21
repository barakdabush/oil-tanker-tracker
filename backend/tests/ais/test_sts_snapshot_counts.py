"""Daily STS counts in market snapshots use the same read-time filters as the Alerts API."""

import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder, count_valid_sts_for_day
from app.services.oil_price_predictor import _consistent_sts
from app.services.sts_event_filter import count_sts_by_day


def _evt(start, *, lat=36.45, lon=22.85, a=538001111, b=538002222, status="detected"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        vessel_a_mmsi=a,
        vessel_b_mmsi=b,
        start_time=start,
        end_time=start + timedelta(hours=3),
        lat=lat,
        lon=lon,
        distance_from_port_km=40.0,
        vessel_a_draft_change=None,
        vessel_b_draft_change=None,
        estimated_volume_barrels=None,
        status=status,
        confidence=0.8 if status == "confirmed" else 0.5,
    )


def _mock_db(events):
    """A session whose first query returns ``events`` (newest first) and the rest nothing."""
    events_result = MagicMock()
    events_result.scalars.return_value.all.return_value = sorted(
        events, key=lambda e: e.start_time, reverse=True
    )
    empty = MagicMock()
    empty.all.return_value = []
    executed = []

    async def fake_execute(stmt):
        executed.append(stmt)
        return events_result if len(executed) == 1 else empty

    db = MagicMock()
    db.execute = AsyncMock(side_effect=fake_execute)
    return db, executed


def test_count_sts_by_day_buckets_by_start_day_and_skips_dismissed():
    d = date(2026, 12, 10)
    t = datetime(2026, 12, 10, 8, tzinfo=timezone.utc)
    events = [
        SimpleNamespace(start_time=t, status="confirmed"),
        SimpleNamespace(start_time=t, status="detected"),
        SimpleNamespace(start_time=t, status="dismissed"),
        SimpleNamespace(start_time=t + timedelta(days=1), status="detected"),
        SimpleNamespace(start_time=t - timedelta(days=5), status="detected"),  # outside the range
    ]
    assert count_sts_by_day(events, d, d + timedelta(days=1)) == {
        d: (2, 1),
        d + timedelta(days=1): (1, 0),
    }


@pytest.mark.asyncio
async def test_day_count_drops_in_port_rows_and_repeats_of_one_pair():
    day = date(2026, 11, 28)
    t = datetime(2026, 11, 28, 6, tzinfo=timezone.utc)
    events = [
        # Haifa pier: the pre-Dec-4 detector stored encounters like this every day
        _evt(t, lat=32.8191, lon=35.0062, a=209969000, b=636015372),
        _evt(t + timedelta(hours=1)),  # real offshore transfer...
        # ...seen again within 24h: one transfer. As in the API, the newest encounter is kept.
        _evt(t + timedelta(hours=3), status="confirmed"),
        _evt(t + timedelta(days=1, hours=12), a=538003333, b=538004444),  # next day
    ]
    db, executed = _mock_db(events)

    assert await count_valid_sts_for_day(db, day) == (1, 1)

    # The read window is padded by a day each side, so dedup sees neighbours across midnight
    sql = str(executed[0].compile(compile_kwargs={"literal_binds": True}))
    assert "2026-11-27" in sql and "2026-11-30" in sql


@pytest.mark.asyncio
async def test_recompute_sts_history_rewrites_only_changed_days():
    rows = [
        SimpleNamespace(snapshot_date=date(2026, 11, 28), sts_events_24h=220, sts_confirmed_24h=90),
        SimpleNamespace(snapshot_date=date(2026, 12, 10), sts_events_24h=2, sts_confirmed_24h=0),
    ]
    rows_result = MagicMock()
    rows_result.all.return_value = rows
    statements = []

    async def fake_execute(stmt):
        statements.append(stmt)
        return rows_result if len(statements) == 1 else MagicMock()

    session = MagicMock()
    session.execute = AsyncMock(side_effect=fake_execute)
    session.commit = AsyncMock()

    class Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *exc):
            return False

    new_counts = {date(2026, 11, 28): (6, 3), date(2026, 12, 10): (2, 0)}

    async def fake_count(_session, target_date, port_context=None):
        return new_counts[target_date]

    with (
        patch("app.services.global_oil_feature_builder.async_session", return_value=Ctx()),
        patch("app.services.global_oil_feature_builder.load_port_context", AsyncMock(return_value=([], []))),
        patch("app.services.global_oil_feature_builder.count_valid_sts_for_day", side_effect=fake_count),
    ):
        changed = await GlobalOilFeatureBuilder().recompute_sts_history()

    assert changed == 1
    updates = [s for s in statements[1:] if s.is_dml]
    assert len(updates) == 1
    params = updates[0].compile().params
    assert params["sts_events_24h"] == 6
    assert params["sts_confirmed_24h"] == 3
    session.commit.assert_awaited_once()


def test_forecast_ignores_sts_counts_before_detector_rules_settled():
    from app.config import settings

    since = settings.STS_SERIES_CONSISTENT_SINCE
    assert _consistent_sts(since - timedelta(days=1), 220) is None
    assert _consistent_sts(since, 3) == 3
    assert _consistent_sts(since, None) is None
