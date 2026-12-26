from unittest.mock import AsyncMock

import pytest


@pytest.fixture(autouse=True)
def _isolated_sar_disk_cache(tmp_path, monkeypatch):
    """Give every test its own empty SAR PNG disk cache so tests never see each other's images."""
    from app.config import settings

    monkeypatch.setattr(settings, "SAR_DISK_CACHE_DIR", str(tmp_path / "sar_cache"))


@pytest.fixture
def no_other_recordings(monkeypatch):
    """For tests of the STS list with a scripted database: no stored recording to join with."""
    from app.services import sts_meetings

    monkeypatch.setattr(sts_meetings, "load_ship_links", AsyncMock(return_value=sts_meetings.ShipLinks({})))
    monkeypatch.setattr(sts_meetings, "load_earlier_events", AsyncMock(return_value=set()))
    monkeypatch.setattr(sts_meetings, "load_recordings", AsyncMock(return_value={}))
