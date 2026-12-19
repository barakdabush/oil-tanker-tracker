"""Unit tests for AIS ingestion filtering, pending buffer replay, and Open Waters normalization."""

import pytest

from app.services import ais_ingestion
from app.utils.dimensions import DimensionGuard


@pytest.fixture(autouse=True)
def reset_ingestion_state(monkeypatch):
    """Reset module-level caches between tests and stub WebSocket broadcast."""
    ais_ingestion._known_tankers.clear()
    ais_ingestion._known_non_tankers.clear()
    ais_ingestion._known_short_vessels.clear()
    ais_ingestion._known_dwts.clear()
    ais_ingestion._pending_positions.clear()
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._short_vessel_dim_updates.clear()
    ais_ingestion._last_saved_positions.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._suspect_positions.clear()
    ais_ingestion._last_vessel_db_updates.clear()
    ais_ingestion._last_ui_updates.clear()
    ais_ingestion._last_seen_timestamps.clear()
    ais_ingestion._known_drafts.clear()
    ais_ingestion._source_stats["aisstream"]["dropped_glitches"] = 0
    ais_ingestion._source_stats["openwaters"]["dropped_glitches"] = 0

    broadcasts = []

    async def fake_broadcast(payload):
        broadcasts.append(payload)

    monkeypatch.setattr(ais_ingestion.manager, "broadcast", fake_broadcast)
    return broadcasts


def test_normalize_openwaters_control_frames():
    assert ais_ingestion._normalize_openwaters_event({"type": "welcome", "limits": {}}) is None
    assert ais_ingestion._normalize_openwaters_event({"type": "ack"}) is None
    assert ais_ingestion._normalize_openwaters_event({"type": "error", "error": "rate limit"}) is None


def test_normalize_openwaters_position_event():
    event = {
        "type": "event",
        "msg_type": "PositionReport",
        "mmsi": 470123456,
        "lat": 26.55,
        "lon": 56.45,
        "time": "2026-11-15T12:00:00Z",
        "source": "aishub",
        "message": {
            "UserID": 470123456,
            "Latitude": 26.55,
            "Longitude": 56.45,
            "Sog": 12.4,
            "Cog": 180.0,
            "TrueHeading": 181,
            "NavigationalStatus": 0,
        },
    }
    normalized = ais_ingestion._normalize_openwaters_event(event)
    assert normalized is not None
    assert normalized["MessageType"] == "PositionReport"
    assert normalized["MetaData"]["MMSI"] == 470123456
    assert normalized["MetaData"]["latitude"] == 26.55
    assert normalized["MetaData"]["Source"] == "openwaters:aishub"
    assert normalized["Message"]["PositionReport"]["Sog"] == 12.4


@pytest.mark.asyncio
async def test_pending_position_replayed_when_static_data_confirms_tanker(reset_ingestion_state):
    mmsi = 538009999
    pos_msg = {
        "MessageType": "PositionReport",
        "MetaData": {
            "MMSI": mmsi,
            "ShipName": "HORMUZ TANKER",
            "latitude": 26.5,
            "longitude": 56.5,
            "time_utc": "2026-11-15T12:00:00Z",
        },
        "Message": {
            "PositionReport": {
                "UserID": mmsi,
                "Latitude": 26.5,
                "Longitude": 56.5,
                "Sog": 11.2,
                "Cog": 95.0,
                "TrueHeading": 95,
                "NavigationalStatus": 0,
            }
        },
    }

    # Position arrives first without ShipType -> buffered, not dropped
    await ais_ingestion._process_message(pos_msg)
    assert mmsi in ais_ingestion._pending_positions
    assert mmsi not in ais_ingestion._known_tankers
    assert len(reset_ingestion_state) == 0

    # Static data arrives confirming ship type 80 (Tanker) -> replays buffered position
    static_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {
            "MMSI": mmsi,
            "ShipName": "HORMUZ TANKER",
            "time_utc": "2026-11-15T12:01:00Z",
        },
        "Message": {
            "ShipStaticData": {
                "UserID": mmsi,
                "Type": 80,
                "Name": "HORMUZ TANKER",
                "ImoNumber": 9123456,
                "MaximumStaticDraught": 145,
            }
        },
    }
    await ais_ingestion._process_message(static_msg)

    assert mmsi in ais_ingestion._known_tankers
    assert mmsi not in ais_ingestion._pending_positions
    assert len(ais_ingestion._position_batch) == 1
    assert ais_ingestion._position_batch[0]["mmsi"] == mmsi
    assert ais_ingestion._position_batch[0]["latitude"] == 26.5
    assert len(reset_ingestion_state) == 1
    assert reset_ingestion_state[0]["mmsi"] == mmsi


@pytest.mark.asyncio
async def test_confirmed_non_tanker_clears_pending_and_is_ignored(reset_ingestion_state):
    mmsi = 470000111
    pos_msg = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "CARGO SHIP", "time_utc": "2026-11-15T12:00:00Z"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 26.4, "Longitude": 56.3, "Sog": 10.0}},
    }
    await ais_ingestion._process_message(pos_msg)
    assert mmsi in ais_ingestion._pending_positions

    static_msg = {
        "MessageType": "StaticDataReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "CARGO SHIP", "time_utc": "2026-11-15T12:01:00Z"},
        "Message": {"StaticDataReport": {"UserID": mmsi, "ReportB": {"ShipType": 70}}},
    }
    await ais_ingestion._process_message(static_msg)

    assert mmsi in ais_ingestion._known_non_tankers
    assert mmsi not in ais_ingestion._known_tankers
    assert mmsi not in ais_ingestion._pending_positions
    assert len(ais_ingestion._position_batch) == 0
    assert len(reset_ingestion_state) == 0


@pytest.mark.asyncio
async def test_stale_position_from_slower_source_is_dropped(reset_ingestion_state):
    mmsi = 538007777
    ais_ingestion._known_tankers.add(mmsi)

    newer_msg = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "TANKER A", "time_utc": "2026-11-16T12:01:00Z", "Source": "aisstream"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 26.5, "Longitude": 56.5, "Sog": 12.0}},
    }
    older_msg = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "TANKER A", "time_utc": "2026-11-16T12:00:00Z", "Source": "openwaters:aishub"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 26.4, "Longitude": 56.4, "Sog": 11.5}},
    }

    await ais_ingestion._process_message(newer_msg)
    await ais_ingestion._process_message(older_msg)

    assert len(ais_ingestion._position_batch) == 1
    assert ais_ingestion._position_batch[0]["source"] == "aisstream"
    assert len(reset_ingestion_state) == 1
    assert reset_ingestion_state[0]["source"] == "aisstream"


@pytest.mark.asyncio
async def test_stream_loop_stops_on_invalid_token():
    calls = 0

    async def fake_connect():
        nonlocal calls
        calls += 1
        raise RuntimeError("received 1008 (policy violation) invalid token")

    await ais_ingestion._run_stream_loop("openwaters.io", fake_connect)
    assert calls == 1


def test_sanitize_ais_draft():
    # AISstream / Open Waters meter values are preserved (never divided by 10 again)
    assert ais_ingestion.sanitize_ais_draft(8.3) == 8.3
    assert ais_ingestion.sanitize_ais_draft(14.5) == 14.5
    assert ais_ingestion.sanitize_ais_draft(22.0) == 22.0

    # Legacy raw AIS decimeter integers (25.5..255) are normalized to meters
    assert ais_ingestion.sanitize_ais_draft(145) == 14.5
    assert ais_ingestion.sanitize_ais_draft(83) == 8.3

    # Invalid / unreported / barge-noise values are rejected instead of polluting DB
    assert ais_ingestion.sanitize_ais_draft(None) is None
    assert ais_ingestion.sanitize_ais_draft(0) is None
    assert ais_ingestion.sanitize_ais_draft(-4.0) is None
    assert ais_ingestion.sanitize_ais_draft(0.42) is None
    assert ais_ingestion.sanitize_ais_draft(0.83) is None
    assert ais_ingestion.sanitize_ais_draft(300) is None
    assert ais_ingestion.sanitize_ais_draft(True) is None
    assert ais_ingestion.sanitize_ais_draft(float("nan")) is None


@pytest.mark.asyncio
async def test_short_vessel_static_data_excluded_and_blocks_subsequent_positions(reset_ingestion_state):
    mmsi = 471186000  # FOCAL STAR (21m x 6m crew/supply launch misreported as tanker type 80)

    # Position arrives first without ship_type -> buffered
    pos_msg = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "FOCAL STAR", "time_utc": "2026-12-03T12:00:00Z"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 25.1675, "Longitude": 56.3781, "Sog": 9.8}},
    }
    await ais_ingestion._process_message(pos_msg)
    assert mmsi in ais_ingestion._pending_positions

    # Static data reports Type=80 (Tanker) but length = 10 + 11 = 21m, beam = 3 + 3 = 6m -> excluded
    static_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": mmsi, "ShipName": "FOCAL STAR", "time_utc": "2026-12-03T12:01:00Z"},
        "Message": {
            "ShipStaticData": {
                "UserID": mmsi,
                "Type": 80,
                "Name": "FOCAL STAR",
                "Dimension": {"A": 10, "B": 11, "C": 3, "D": 3},
            }
        },
    }
    await ais_ingestion._process_message(static_msg)

    assert mmsi in ais_ingestion._known_short_vessels
    assert mmsi not in ais_ingestion._known_tankers
    assert mmsi not in ais_ingestion._pending_positions
    assert mmsi not in ais_ingestion._vessel_batch
    assert len(ais_ingestion._position_batch) == 0
    assert len(reset_ingestion_state) == 0

    # Subsequent position report WITH ShipType=80 must still be dropped (not re-whitelisted!)
    pos_msg_typed = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "FOCAL STAR", "ShipType": 80, "time_utc": "2026-12-03T12:05:00Z"},
        "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 25.18, "Longitude": 56.40, "Sog": 10.2}},
    }
    await ais_ingestion._process_message(pos_msg_typed)

    assert mmsi not in ais_ingestion._known_tankers
    assert len(ais_ingestion._position_batch) == 0
    assert len(reset_ingestion_state) == 0


@pytest.mark.asyncio
async def test_extended_class_b_short_dimension_rejected_immediately(reset_ingestion_state):
    mmsi = 244670165  # 23m harbor lube-oil boat
    ext_b_msg = {
        "MessageType": "ExtendedClassBPositionReport",
        "MetaData": {"MMSI": mmsi, "ShipName": "OLIESERVICE 4", "time_utc": "2026-12-03T12:00:00Z"},
        "Message": {
            "ExtendedClassBPositionReport": {
                "UserID": mmsi,
                "Type": 80,
                "Latitude": 51.91,
                "Longitude": 4.41,
                "Sog": 6.5,
                "Dimension": {"A": 12, "B": 11, "C": 2, "D": 3},
            }
        },
    }
    await ais_ingestion._process_message(ext_b_msg)

    assert mmsi in ais_ingestion._known_short_vessels
    assert mmsi not in ais_ingestion._known_tankers
    assert len(ais_ingestion._position_batch) == 0
    assert len(reset_ingestion_state) == 0


@pytest.mark.asyncio
async def test_swapped_ais_dimensions_kept_and_corrected_length_recovers(reset_ingestion_state):
    # 1. Swapped AIS dimensions (length=16m, beam=63m) -> kept as commercial tanker
    swapped_mmsi = 620999702
    swapped_static = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": swapped_mmsi, "ShipName": "AL KHWAJA", "time_utc": "2026-12-03T12:00:00Z"},
        "Message": {
            "ShipStaticData": {
                "UserID": swapped_mmsi,
                "Type": 82,
                "Name": "AL KHWAJA",
                "Dimension": {"A": 8, "B": 8, "C": 31, "D": 32},
            }
        },
    }
    await ais_ingestion._process_message(swapped_static)
    assert swapped_mmsi in ais_ingestion._known_tankers
    assert swapped_mmsi not in ais_ingestion._known_short_vessels

    # 2. Recovery when a previously-short vessel fixes its AIS dimensions to 180m
    fix_mmsi = 538008888
    ais_ingestion._known_short_vessels.add(fix_mmsi)
    fixed_static = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": fix_mmsi, "ShipName": "FIXED TANKER", "time_utc": "2026-12-03T12:02:00Z"},
        "Message": {
            "ShipStaticData": {
                "UserID": fix_mmsi,
                "Type": 80,
                "Name": "FIXED TANKER",
                "Dimension": {"A": 140, "B": 40, "C": 16, "D": 16},
            }
        },
    }
    await ais_ingestion._process_message(fixed_static)
    assert fix_mmsi not in ais_ingestion._known_short_vessels
    assert fix_mmsi in ais_ingestion._known_tankers


@pytest.mark.asyncio
async def test_whitelisted_short_vessel_queues_dim_update_while_unseen_does_not(reset_ingestion_state):
    # 1. Never-whitelisted short vessel -> NOT queued for DB dimension update
    unseen_mmsi = 471186001
    await ais_ingestion._process_message(
        {
            "MessageType": "ShipStaticData",
            "MetaData": {"MMSI": unseen_mmsi, "ShipName": "NEW LAUNCH", "time_utc": "2026-12-03T12:00:00Z"},
            "Message": {
                "ShipStaticData": {
                    "UserID": unseen_mmsi,
                    "Type": 80,
                    "Name": "NEW LAUNCH",
                    "Dimension": {"A": 10, "B": 11, "C": 3, "D": 3},
                }
            },
        }
    )
    assert unseen_mmsi in ais_ingestion._known_short_vessels
    assert unseen_mmsi not in ais_ingestion._short_vessel_dim_updates

    # 2. Previously-whitelisted vessel (already in _known_tankers / DB with length=NULL)
    #    -> removed from whitelist AND queued for dimension-only DB UPDATE (persists across restarts)
    whitelisted_mmsi = 471186002
    ais_ingestion._known_tankers.add(whitelisted_mmsi)
    await ais_ingestion._process_message(
        {
            "MessageType": "ShipStaticData",
            "MetaData": {"MMSI": whitelisted_mmsi, "ShipName": "OLD LAUNCH", "time_utc": "2026-12-03T12:01:00Z"},
            "Message": {
                "ShipStaticData": {
                    "UserID": whitelisted_mmsi,
                    "Type": 80,
                    "Name": "OLD LAUNCH",
                    "Dimension": {"A": 10, "B": 11, "C": 3, "D": 3},
                }
            },
        }
    )
    assert whitelisted_mmsi not in ais_ingestion._known_tankers
    assert whitelisted_mmsi in ais_ingestion._known_short_vessels
    assert whitelisted_mmsi not in ais_ingestion._vessel_batch
    assert ais_ingestion._short_vessel_dim_updates[whitelisted_mmsi] == {
        "mmsi": whitelisted_mmsi,
        "length": 21.0,
        "beam": 6.0,
    }


def test_dimension_guard_small_length_not_rejected():
    """New dimensions with length < 60 m must not be rejected as 'known_fits_deadweight'.

    dwt_fit() returns None for such lengths (estimate_dwt_from_dimensions rejects
    length < 60 m), so the guard should fall through to the persistence logic
    instead of immediately discarding the new dimensions.
    """
    guard = DimensionGuard()
    # known dimensions (84 x 14) fit the deadweight; new dimensions (50 x 12) have
    # length < 60 m, so dwt_fit(new) is None.
    decision = guard.evaluate(
        mmsi=374583000,
        known_len=84.0,
        known_beam=14.0,
        new_len=50.0,
        new_beam=12.0,
        dwt=10000.0,
    )
    assert decision.reason != "known_fits_deadweight"
    # The new dimensions should be pending confirmation (unconfirmed_conflict)
    assert decision.reason == "unconfirmed_conflict"
    assert guard._pending[374583000] == (50.0, 12.0, 1)





