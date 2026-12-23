import pytest


@pytest.fixture(autouse=True)
def _isolated_sar_disk_cache(tmp_path, monkeypatch):
    """Give every test its own empty SAR PNG disk cache so tests never see each other's images."""
    from app.config import settings

    monkeypatch.setattr(settings, "SAR_DISK_CACHE_DIR", str(tmp_path / "sar_cache"))
