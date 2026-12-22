import httpx
import pytest

from app.services import ais_ingestion, openwaters_list


def _feature(mmsi, **changes):
    properties = {
        "mmsi": mmsi, "name": "SOLAR TINE", "type": 80, "seen": "2026-12-22T23:01:45Z", "source": "aishub",
        "sog": 0.7, "cog": 269, "heading": 90, "nav_status": 0, "imo": 9898527, "callsign": "D5XD3",
        "destination": "BEGNE", "draught": 10.4, "eta": "12-24 10:00",
        "to_bow": 146, "to_stern": 37, "to_port": 10, "to_starboard": 22,
    }
    properties.update(changes)
    return {"geometry": {"type": "Point", "coordinates": [3.77, 51.16]}, "properties": properties}


@pytest.fixture(autouse=True)
def clean_state():
    for cache in (
        ais_ingestion._known_tankers, ais_ingestion._known_short_vessels, ais_ingestion._known_non_tankers,
        ais_ingestion._vessel_batch, ais_ingestion._position_batch, ais_ingestion._pending_positions,
        ais_ingestion._last_seen_timestamps, ais_ingestion._last_trusted_positions,
        ais_ingestion._last_saved_positions, ais_ingestion._last_vessel_db_updates,
        ais_ingestion._imo_to_active_mmsi, ais_ingestion._listed_static,
        ais_ingestion._known_lengths, ais_ingestion._known_beams, ais_ingestion._known_dwts,
    ):
        cache.clear()


async def test_a_tanker_we_did_not_know_is_added_with_its_position():
    newer, unknown = await ais_ingestion._apply_tanker_list([_feature(636019990)])

    assert (newer, unknown) == (1, 1)
    vessel = ais_ingestion._vessel_batch[636019990]
    assert (vessel["name"], vessel["ship_type"], vessel["length"], vessel["destination"]) == (
        "SOLAR TINE", 80, 183, "BEGNE",
    )
    assert vessel["last_source"] == "openwaters:aishub"
    assert [(p["mmsi"], p["latitude"], p["longitude"]) for p in ais_ingestion._position_batch] == [
        (636019990, 51.16, 3.77)
    ]


async def test_an_entry_we_already_have_changes_nothing():
    await ais_ingestion._apply_tanker_list([_feature(636019990)])
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()

    assert await ais_ingestion._apply_tanker_list([_feature(636019990)]) == (0, 0)
    assert not ais_ingestion._vessel_batch and not ais_ingestion._position_batch


async def test_a_harbour_craft_is_left_out():
    craft = _feature(205000001, imo=None, to_bow=20, to_stern=10, to_port=4, to_starboard=4)

    assert await ais_ingestion._apply_tanker_list([craft]) == (0, 0)

    assert 205000001 not in ais_ingestion._known_tankers
    assert not ais_ingestion._vessel_batch and not ais_ingestion._position_batch


def test_eta_text_is_read_and_a_missing_one_ignored():
    assert openwaters_list._eta("12-24 10:05") == {"Month": 12, "Day": 24, "Hour": 10, "Minute": 5}
    assert openwaters_list._eta(None) is None


async def test_the_list_is_asked_for_tankers_in_the_given_boxes():
    def answer(request):
        assert request.headers["Authorization"] == "Bearer token"
        assert request.url.params["type"] == "80-89"
        assert request.url.params.get_list("bbox") == ["1,2,3,4", "5,6,7,8"]
        return httpx.Response(200, json={"features": [_feature(636019990)]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        features = await openwaters_list.fetch_tankers(client, "https://x/v1/vessels", "token", [[1, 2, 3, 4], [5, 6, 7, 8]])

    assert len(features) == 1
