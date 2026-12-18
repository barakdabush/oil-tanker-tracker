"""Regression tests for StatementIngestor rate-limit cooldown (exponential backoff)."""

import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.statements.ingestor import StatementIngestor


def test_host_failures_initialized():
    """StatementIngestor should initialize _host_failures as an empty dict."""
    ingestor = StatementIngestor()
    assert hasattr(ingestor, "_host_failures")
    assert ingestor._host_failures == {}


def _make_channel(key="news.google.com"):
    channel = MagicMock()
    channel.key = key
    channel.enabled = True
    channel.interval_minutes = 15
    channel.kind = "google_news"
    channel.language = "en"
    channel.settings = {}
    channel.domains = ()
    return channel


def _mock_session():
    """Create a mock async_session context manager returning empty last_fetched_at."""
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.all.return_value = []
    mock_session.execute.return_value = mock_result
    mock_session_class = MagicMock()
    mock_session_class.return_value.__aenter__.return_value = mock_session
    return mock_session_class


def _mock_kinds_429():
    """Patch KINDS so fetch raises a 429 HTTPStatusError."""
    mock_kinds = MagicMock()
    mock_kinds.__getitem__.return_value.fetch = AsyncMock(
        side_effect=httpx.HTTPStatusError(
            "429 Too Many Requests",
            request=httpx.Request("GET", "https://news.google.com/rss/search"),
            response=httpx.Response(429),
        )
    )
    return mock_kinds


def _mock_kinds_ok():
    """Patch KINDS so fetch returns an empty list."""
    mock_kinds = MagicMock()
    mock_kinds.__getitem__.return_value.fetch = AsyncMock(return_value=[])
    return mock_kinds


@pytest.mark.asyncio
async def test_fetch_due_channels_exponential_backoff():
    """fetch_due_channels should double cooldown on consecutive 429s for the same host."""
    ingestor = StatementIngestor()
    channel = _make_channel()
    client = AsyncMock()

    with patch("app.statements.ingestor.async_session", _mock_session()):
        with patch("app.statements.ingestor.KINDS", _mock_kinds_429()):
            # First call: should set cooldown to 30 min (default)
            results = await ingestor.fetch_due_channels(client, [channel])
            assert ingestor._host_failures["news.google.com"] == 1
            assert ingestor._host_cooldown["news.google.com"] is not None

            # Second call during cooldown: channel should be skipped
            results2 = await ingestor.fetch_due_channels(client, [channel])
            assert ingestor._host_failures["news.google.com"] == 1  # not incremented, skipped

            # Advance time past cooldown and call again: should double to 60 min
            ingestor._host_cooldown["news.google.com"] = datetime.now(timezone.utc) - timedelta(minutes=1)
            results3 = await ingestor.fetch_due_channels(client, [channel])
            assert ingestor._host_failures["news.google.com"] == 2
            # Cooldown should now be 60 min (30 * 2^1)
            expected_cooldown = 30 * 60 * 2  # seconds
            actual_cooldown = (
                ingestor._host_cooldown["news.google.com"] - datetime.now(timezone.utc)
            ).total_seconds()
            assert abs(actual_cooldown - expected_cooldown) < 5  # within 5 seconds


@pytest.mark.asyncio
async def test_fetch_due_channels_resets_failures_on_success():
    """fetch_due_channels should reset failure count when a host succeeds."""
    ingestor = StatementIngestor()
    channel = _make_channel()
    client = AsyncMock()

    with patch("app.statements.ingestor.async_session", _mock_session()):
        with patch("app.statements.ingestor.KINDS", _mock_kinds_429()):
            # First call: 429
            await ingestor.fetch_due_channels(client, [channel])
            assert ingestor._host_failures["news.google.com"] == 1

        # Second call: success (no 429) - clear cooldown first
        ingestor._host_cooldown.pop("news.google.com", None)
        with patch("app.statements.ingestor.KINDS", _mock_kinds_ok()):
            await ingestor.fetch_due_channels(client, [channel])
            assert ingestor._host_failures["news.google.com"] == 0