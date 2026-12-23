"""A second MMSI echoing an IMO-registered ship's name and position is dropped at ingestion.

Case from production (Dec 2026): BELLA SKY, 636026184 (IMO 9337511) and 636028184 (no IMO),
5 m apart off Panama, both 183 m. The 30-minute dedup audit retired the echo, but each new
message put it back, so the post-deploy uniqueness smoke check kept failing.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services import ais_ingestion as ai

REAL, ECHO = 636026184, 636028184
T0 = datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for cache in (
        ai._known_tankers, ai._known_non_tankers, ai._known_short_vessels, ai._known_dwts,
        ai._pending_positions, ai._vessel_batch, ai._last_saved_positions, ai._last_trusted_positions,
        ai._last_real_ais_positions, ai._suspect_positions, ai._last_vessel_db_updates, ai._last_ui_updates,
        ai._last_seen_timestamps, ai._known_lengths, ai._vessel_name_to_mmsi, ai._real_mmsi_names,
        ai._imo_to_active_mmsi, ai._suppressed_twin_positions,
    ):
        cache.clear()
    ai._position_batch.clear()
    monkeypatch.setattr(ai, "_imo_mmsi_cache", (0.0, set()))

    async def fake_broadcast(payload):
        return None

    monkeypatch.setattr(ai.manager, "broadcast", fake_broadcast)

    ai._known_tankers.update({REAL, ECHO})
    ai._register_real_vessel_name("BELLA SKY", REAL)
    ai._register_real_vessel_name("BELLA SKY", ECHO)
    ai._imo_to_active_mmsi[9337511] = REAL
    ai._known_lengths.update({REAL: 183.0, ECHO: 183.0})


def _pos(mmsi, lat, lon, t):
    return {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "BELLA SKY", "time_utc": t.isoformat(), "Source": "aisstream"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": lat, "Longitude": lon, "Sog": 0.1, "Cog": 10.0}},
    }


def _saved(mmsi):
    return [p for p in ai._position_batch if p["mmsi"] == mmsi]


@pytest.mark.asyncio
async def test_echo_next_to_its_imo_twin_is_dropped():
    await ai._process_message(_pos(REAL, 8.836633, -79.544402, T0))
    await ai._process_message(_pos(ECHO, 8.836647, -79.544358, T0 + timedelta(minutes=9)))
    assert len(_saved(REAL)) == 1 and _saved(ECHO) == []
    assert ai._suppressed_twin_positions == {ECHO: 1}
    assert ai.get_ingestion_stats()["suppressed_twin_mmsis"] == 1


@pytest.mark.asyncio
async def test_the_imo_holder_itself_is_never_dropped():
    await ai._process_message(_pos(ECHO, 8.836647, -79.544358, T0))
    await ai._process_message(_pos(REAL, 8.836633, -79.544402, T0 + timedelta(minutes=1)))
    assert len(_saved(REAL)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lat, lon, minutes, echo_length",
    [
        (8.90, -79.544, 9, 183.0),        # 7 km away: a different ship with the same name
        (8.836647, -79.544358, 45, 183.0),  # the IMO ship not heard for 45 min
        (8.836647, -79.544358, 9, 99.0),    # clearly a different hull
    ],
)
async def test_not_an_echo(lat, lon, minutes, echo_length):
    ai._known_lengths[ECHO] = echo_length
    await ai._process_message(_pos(REAL, 8.836633, -79.544402, T0))
    await ai._process_message(_pos(ECHO, lat, lon, T0 + timedelta(minutes=minutes)))
    assert len(_saved(ECHO)) == 1
    assert ai._suppressed_twin_positions == {}


@pytest.mark.asyncio
async def test_two_ships_without_imo_are_left_to_the_audit():
    ai._imo_to_active_mmsi.clear()
    await ai._process_message(_pos(REAL, 8.836633, -79.544402, T0))
    await ai._process_message(_pos(ECHO, 8.836647, -79.544358, T0 + timedelta(minutes=1)))
    assert len(_saved(ECHO)) == 1
