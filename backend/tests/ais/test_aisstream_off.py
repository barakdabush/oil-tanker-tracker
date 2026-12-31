"""aisstream.io is deprecated: unless switched on, we neither connect to it nor report it as a feed."""

from unittest.mock import AsyncMock

import pytest

from app.api.system import _normalize_ais_sources
from app.services import ais_ingestion


async def _connected_sources(monkeypatch, enabled: bool) -> list[str]:
    started = []

    async def record(source_name, *_args, **_kwargs):
        started.append(source_name)

    monkeypatch.setattr(ais_ingestion.settings, "AISSTREAM_ENABLED", enabled)
    monkeypatch.setattr(ais_ingestion.settings, "AIS_API_KEY", "configured-key")
    monkeypatch.setattr(ais_ingestion, "_run_stream_loop", record)
    monkeypatch.setattr(ais_ingestion, "_coverage_monitor_loop", AsyncMock())
    monkeypatch.setattr(ais_ingestion, "async_session", None)  # no database: seeding fails and is logged
    await ais_ingestion.start_ais_ingestion()
    return started


@pytest.mark.parametrize("enabled", [False, True])
async def test_aisstream_is_connected_and_reported_only_when_switched_on(monkeypatch, enabled):
    started = await _connected_sources(monkeypatch, enabled)
    feeds, telemetry = _normalize_ais_sources(ais_ingestion.get_ingestion_stats())

    assert ("aisstream.io" in started) is enabled
    assert any(name.startswith("openwaters.io") for name in started)
    assert ("aisstream" in feeds) is enabled
    assert ("ais_global_active" in telemetry) is enabled
