"""BarentsWatch (Norway) open AIS feed: field conversion, tanker filtering, token, pipeline."""

from datetime import datetime, timezone

import httpx
import pytest

from app.services import ais_ingestion
from app.services import barentswatch_ingestion as bw

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _rec(mmsi=219805000, ship_type=85, draught=70, msgtime="2026-12-20T12:00:05+00:00", **kw):
    rec = {
        "mmsi": mmsi, "msgtime": msgtime, "altitude": None, "courseOverGround": 64.6,
        "latitude": 59.341907, "longitude": 10.517248, "navigationalStatus": 1, "rateOfTurn": 0,
        "speedOverGround": 0, "trueHeading": 175, "imoNumber": 9722405, "callSign": "OWPW2",
        "name": "TERNFJORD", "destination": "SLAGEN", "eta": "12211800", "draught": draught,
        "shipLength": 147, "shipWidth": 22, "shipType": ship_type, "dimensionA": 120,
        "dimensionB": 27, "dimensionC": 4, "dimensionD": 18, "positionFixingDeviceType": 1, "reportClass": "A",
    }
    rec.update(kw)
    return rec


def test_draught_is_converted_from_tenths_of_a_metre():
    assert bw.draught_metres(70) == 7.0  # the 147 m tanker in the BarentsWatch example
    assert bw.draught_metres(None) is None
    assert bw.draught_metres(0) is None


def test_eta_string_is_unpacked():
    assert bw.decode_eta("12211800") == {"Month": 12, "Day": 21, "Hour": 18, "Minute": 0}
    assert bw.decode_eta("00000000") == {}
    assert bw.decode_eta("00002460") == {}
    assert bw.decode_eta(None) == {}


def test_messages_shape():
    static = bw.static_message(_rec())["Message"]["ShipStaticData"]
    assert static["Type"] == 85 and static["MaximumStaticDraught"] == 7.0
    assert static["Dimension"] == {"A": 120, "B": 27, "C": 4, "D": 18}
    pos = bw.position_message(_rec(trueHeading=511))
    assert pos["Message"]["PositionReport"]["Latitude"] == 59.341907
    assert pos["Message"]["PositionReport"]["TrueHeading"] is None
    assert pos["MetaData"]["ShipType"] == 85 and pos["MetaData"]["Source"] == "barentswatch"


def test_poller_keeps_tankers_and_sends_static_only_when_it_changes():
    poller = bw.BarentsWatchPoller(now=T0)
    first = poller.messages([_rec(), _rec(mmsi=257000001, ship_type=30)])
    assert [m["MessageType"] for m in first] == ["ShipStaticData", "PositionReport"]

    again = poller.messages([_rec(msgtime="2026-12-20T12:01:05+00:00", latitude=59.35)])
    assert [m["MessageType"] for m in again] == ["PositionReport"]

    loaded = poller.messages([_rec(msgtime="2026-12-20T12:02:05+00:00", draught=95)])
    assert [m["MessageType"] for m in loaded] == ["ShipStaticData", "PositionReport"]
    assert loaded[0]["Message"]["ShipStaticData"]["MaximumStaticDraught"] == 9.5


def test_poller_cursor_follows_newest_msgtime_including_non_tankers():
    poller = bw.BarentsWatchPoller(now=T0)
    assert poller.since == datetime(2026, 12, 20, 11, 45, tzinfo=timezone.utc)
    poller.messages([_rec(msgtime="2026-12-20T12:00:05+00:00"),
                     _rec(mmsi=257000001, ship_type=30, msgtime="2026-12-20T12:00:41.8449617+00:00")])
    assert poller.since == datetime(2026, 12, 20, 12, 0, 41, 844961, tzinfo=timezone.utc)
    poller.messages([])
    assert poller.since == datetime(2026, 12, 20, 12, 0, 41, 844961, tzinfo=timezone.utc)


def _mock_client(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(bw.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))


@pytest.mark.asyncio
async def test_poll_loop_gets_a_token_and_sends_it(monkeypatch):
    seen = []

    def handler(request):
        if str(request.url) == bw.TOKEN_URL:
            body = request.content.decode()
            assert "scope=ais" in body and "grant_type=client_credentials" in body and "client_id=cid" in body
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        seen.append((request.url.path, dict(request.url.params), request.headers.get("Authorization")))
        return httpx.Response(200, json=[_rec()])

    _mock_client(monkeypatch, handler)
    consumed = []

    async def consume(msg):
        consumed.append(msg)
        if len(consumed) == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        await bw.poll_barentswatch_forever(consume, "cid", "secret", poll_seconds=0.01)
    path, params, auth = seen[0]
    assert path == "/v1/latest/combined" and auth == "Bearer tok"
    assert params["modelType"] == "Full" and "since" in params


@pytest.mark.asyncio
async def test_refused_credentials_stop_the_feed(monkeypatch):
    _mock_client(monkeypatch, lambda request: httpx.Response(400, json={"error": "invalid_client"}))

    async def consume(msg):
        raise AssertionError("nothing should be consumed")

    with pytest.raises(bw.BarentsWatchAuthError):
        await bw.poll_barentswatch_forever(consume, "bad", "bad", poll_seconds=0.01)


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
    ais_ingestion._source_stats["barentswatch"].update(messages_received=0, tanker_positions=0, dropped_glitches=0)

    async def fake_broadcast(payload):
        return None

    monkeypatch.setattr(ais_ingestion.manager, "broadcast", fake_broadcast)


@pytest.mark.asyncio
async def test_barentswatch_tanker_flows_through_the_shared_pipeline(fresh_pipeline):
    poller = bw.BarentsWatchPoller(now=T0)
    for msg in poller.messages([_rec()]):
        await ais_ingestion._consume_barentswatch(msg)
    mmsi = 219805000
    assert mmsi in ais_ingestion._known_tankers
    assert ais_ingestion._known_drafts.get(mmsi) == 7.0
    assert [p["latitude"] for p in ais_ingestion._position_batch if p["mmsi"] == mmsi] == [59.341907]
    stats = ais_ingestion.get_ingestion_stats()["barentswatch"]
    assert stats["messages_received"] == 2 and stats["tanker_positions"] == 1
