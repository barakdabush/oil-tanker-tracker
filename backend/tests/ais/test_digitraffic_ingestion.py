"""Digitraffic (Finland) open AIS feed: field conversion, tanker filtering, cursors, pipeline."""

from datetime import datetime, timezone

import httpx
import pytest

from app.services import ais_ingestion
from app.services import digitraffic_ingestion as dt

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
T0_MS = int(T0.timestamp() * 1000)


def _vessel(mmsi=230123000, ship_type=80, draught=112, ts=T0_MS, name="BALTIC TANKER"):
    return {
        "mmsi": mmsi,
        "name": name,
        "shipType": ship_type,
        "referencePointA": 150,
        "referencePointB": 33,
        "referencePointC": 16,
        "referencePointD": 16,
        "posType": 1,
        "draught": draught,
        "imo": 9301234,
        "callSign": "OJAB ",
        "eta": (12 << 16) | (24 << 11) | (6 << 6) | 30,
        "timestamp": ts,
        "destination": "FIPRV ",
    }


def _feature(mmsi=230123000, lat=60.1, lon=26.9, ts=T0_MS, sog=12.3, cog=85.0, heading=84):
    return {
        "mmsi": mmsi,
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "mmsi": mmsi,
            "sog": sog,
            "cog": cog,
            "navStat": 0,
            "rot": 0,
            "posAcc": True,
            "raim": False,
            "heading": heading,
            "timestamp": 12,
            "timestampExternal": ts,
        },
    }


def test_draught_is_converted_from_tenths_of_a_metre():
    assert dt.draught_metres(112) == 11.2
    assert dt.draught_metres(255) == 25.5
    assert dt.draught_metres(0) is None
    assert dt.draught_metres(None) is None


def test_eta_bit_field_is_unpacked():
    raw = (12 << 16) | (24 << 11) | (6 << 6) | 30
    assert dt.decode_ais_eta(raw) == {"Month": 12, "Day": 24, "Hour": 6, "Minute": 30}
    assert dt.decode_ais_eta(0) == {}


def test_static_message_matches_aisstream_shape():
    msg = dt.static_message(_vessel())
    static = msg["Message"]["ShipStaticData"]
    assert msg["MessageType"] == "ShipStaticData"
    assert static["Type"] == 80
    assert static["MaximumStaticDraught"] == 11.2
    assert static["Dimension"] == {"A": 150, "B": 33, "C": 16, "D": 16}
    assert static["CallSign"] == "OJAB"
    assert static["Destination"] == "FIPRV"
    assert static["Eta"]["Day"] == 24
    assert msg["MetaData"]["Source"] == "digitraffic"


def test_position_message_drops_not_available_values():
    msg = dt.position_message(_feature(sog=102.3, cog=360.0, heading=511), ship_type=80)
    pos = msg["Message"]["PositionReport"]
    assert (pos["Latitude"], pos["Longitude"]) == (60.1, 26.9)
    assert pos["Sog"] is None and pos["Cog"] is None and pos["TrueHeading"] is None
    assert msg["MetaData"]["ShipType"] == 80
    assert msg["MetaData"]["time_utc"] == T0.isoformat()


def test_poller_keeps_tankers_and_unknowns_and_skips_other_ships():
    poller = dt.DigitrafficPoller(now=T0)
    static = poller.vessels_messages([_vessel(1, 80), _vessel(2, 70), _vessel(3, 84)])
    assert [m["MetaData"]["MMSI"] for m in static] == [1, 3]

    positions = poller.locations_messages(
        {"type": "FeatureCollection", "features": [_feature(1), _feature(2), _feature(3), _feature(4)]}
    )
    by_mmsi = {m["MetaData"]["MMSI"]: m["MetaData"] for m in positions}
    assert set(by_mmsi) == {1, 3, 4}  # the cargo ship is skipped; the unknown one is left to the pipeline
    assert by_mmsi[1]["ShipType"] == 80 and by_mmsi[1]["ShipName"] == "BALTIC TANKER"
    assert "ShipType" not in by_mmsi[4]


def test_poller_cursors_advance_past_the_newest_record():
    poller = dt.DigitrafficPoller(now=T0)
    assert poller.vessels_from_ms is None
    assert poller.locations_from_ms == T0_MS - 15 * 60 * 1000

    poller.vessels_messages([_vessel(1, ts=T0_MS + 5), _vessel(2, ts=T0_MS + 9)])
    poller.locations_messages({"features": [_feature(1, ts=T0_MS + 20), _feature(2, ts=T0_MS + 7)]})
    assert poller.vessels_from_ms == T0_MS + 10
    assert poller.locations_from_ms == T0_MS + 21

    poller.locations_messages({"features": []})  # an empty poll keeps the cursor
    assert poller.locations_from_ms == T0_MS + 21


@pytest.mark.asyncio
async def test_poll_loop_requests_both_endpoints_with_cursor(monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, dict(request.url.params), request.headers.get("Digitraffic-User")))
        if request.url.path.endswith("/vessels"):
            return httpx.Response(200, json=[_vessel()])
        return httpx.Response(200, json={"type": "FeatureCollection", "features": [_feature()]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        dt.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
    )
    consumed = []

    async def consume(msg):
        consumed.append(msg)
        if len(consumed) == 2:
            raise KeyboardInterrupt  # stop after one poll

    with pytest.raises(KeyboardInterrupt):
        await dt.poll_digitraffic_forever(consume, "https://meri.digitraffic.fi", poll_seconds=0.01)

    assert [c[0] for c in calls] == ["/api/ais/v1/vessels", "/api/ais/v1/locations"]
    assert calls[0][1] == {}  # first static poll: the API's default 24 h
    assert int(calls[1][1]["from"]) > 0
    assert calls[0][2] == dt.USER_AGENT
    assert [m["MessageType"] for m in consumed] == ["ShipStaticData", "PositionReport"]


@pytest.fixture
def fresh_pipeline(monkeypatch):
    for cache in (
        ais_ingestion._known_tankers, ais_ingestion._known_non_tankers, ais_ingestion._known_short_vessels,
        ais_ingestion._known_dwts, ais_ingestion._pending_positions, ais_ingestion._vessel_batch,
        ais_ingestion._last_saved_positions, ais_ingestion._last_trusted_positions,
        ais_ingestion._suspect_positions, ais_ingestion._last_vessel_db_updates, ais_ingestion._last_ui_updates,
        ais_ingestion._last_seen_timestamps, ais_ingestion._known_drafts, ais_ingestion._known_lengths,
        ais_ingestion._known_beams,
    ):
        cache.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._short_vessel_dim_updates.clear()
    ais_ingestion._source_stats["digitraffic"].update(messages_received=0, tanker_positions=0, dropped_glitches=0)

    async def fake_broadcast(payload):
        return None

    monkeypatch.setattr(ais_ingestion.manager, "broadcast", fake_broadcast)


@pytest.mark.asyncio
async def test_digitraffic_tanker_flows_through_the_shared_pipeline(fresh_pipeline):
    poller = dt.DigitrafficPoller(now=T0)
    for msg in poller.vessels_messages([_vessel()]):
        await ais_ingestion._consume_digitraffic(msg)
    for msg in poller.locations_messages({"features": [_feature()]}):
        await ais_ingestion._consume_digitraffic(msg)

    mmsi = 230123000
    assert mmsi in ais_ingestion._known_tankers
    assert ais_ingestion._known_drafts.get(mmsi) == 11.2  # metres, not tenths
    saved = [p for p in ais_ingestion._position_batch if p["mmsi"] == mmsi]
    assert len(saved) == 1 and saved[0]["latitude"] == 60.1
    stats = ais_ingestion.get_ingestion_stats()["digitraffic"]
    assert stats["messages_received"] == 2
    assert stats["tanker_positions"] == 1
