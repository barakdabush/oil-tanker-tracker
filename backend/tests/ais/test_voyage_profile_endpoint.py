"""The draft and speed chart of a ship, asked through the endpoint itself."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.api import vessels


async def test_voyage_profile_returns_speed_and_only_possible_drafts(monkeypatch):
    positions = [
        SimpleNamespace(time=datetime(2026, 12, 1, hour, tzinfo=timezone.utc), mmsi=1, latitude=25.0,
                        longitude=56.5, speed=12.0, draft=draft)
        for hour, draft in enumerate((20.5, 1.91))  # 1.91 m is impossible for a 330 m hull
    ]
    ship = MagicMock()
    ship.scalar_one_or_none.return_value = SimpleNamespace(name="T", length=330, destination=None)
    db = AsyncMock()
    db.execute.side_effect = [ship, MagicMock(all=lambda: positions), MagicMock(all=lambda: [])]
    no_destination = SimpleNamespace(destination_lat=None, destination_lon=None, resolved_destination_name=None)
    monkeypatch.setattr(vessels, "get_vessel_schedule", AsyncMock(return_value=no_destination))

    profile = await vessels.get_vessel_voyage_profile(1, hours=24, max_points=1500, db=db)

    assert [point["speed_knots"] for point in profile["points"]] == [12.0, 12.0]
    assert [point["draft_m"] for point in profile["points"]] == [20.5, None]
