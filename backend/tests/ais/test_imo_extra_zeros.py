"""Some ships send their IMO number with two extra zeros: 921525600 for 9215256."""

from unittest.mock import AsyncMock

import pytest

from app.services import ais_ingestion, barentswatch_ingestion, digitraffic_ingestion, openwaters_list
from app.utils.mmsi_mid import read_imo

MMSI = 257514000


@pytest.mark.parametrize("sent, meant", [
    (921525600, 9215256),
    (105116100, 1051161),
    (9215256, 9215256),
    (921525700, 921525700),  # 9215257 fails the check digit
    (921525610, 921525610),
    (249115000, 249115000),  # an MMSI in the wrong field
    (999000000, 999000000),
    (92152560, 92152560),
    (0, 0),
    (None, None),
    ("921525600", "921525600"),
])
def test_read_imo(sent, meant):
    assert read_imo(sent) == meant


def _aisstream(imo):
    static = {"UserID": MMSI, "Type": 80, "ImoNumber": imo, "Name": "BOW SPRING",
              "Dimension": {"A": 150, "B": 33, "C": 16, "D": 17}}
    return {"MessageType": "ShipStaticData", "MetaData": {"MMSI": MMSI}, "Message": {"ShipStaticData": static}}


def _digitraffic(imo):
    return digitraffic_ingestion.static_message({
        "mmsi": MMSI, "name": "BOW SPRING", "shipType": 80, "imo": imo, "timestamp": 1_798_000_000_000,
        "referencePointA": 150, "referencePointB": 33, "referencePointC": 16, "referencePointD": 17,
    })


def _barentswatch(imo):
    return barentswatch_ingestion.static_message({
        "mmsi": MMSI, "name": "BOW SPRING", "shipType": 80, "imoNumber": imo, "msgtime": "2026-12-20T12:00:05+00:00",
        "dimensionA": 150, "dimensionB": 33, "dimensionC": 16, "dimensionD": 17,
    })


def _openwaters(imo):
    return openwaters_list.static_message({
        "geometry": {"coordinates": [5.0, 60.0]},
        "properties": {"mmsi": MMSI, "name": "BOW SPRING", "type": 80, "imo": imo,
                       "to_bow": 150, "to_stern": 33, "to_port": 16, "to_starboard": 17},
    })


@pytest.fixture
def noted(monkeypatch):
    """The IMO numbers that go into the history of the ship."""
    numbers = []
    for name, empty in {"_vessel_batch": {}, "_known_tankers": {MMSI}, "_imo_to_active_mmsi": {}}.items():
        monkeypatch.setattr(ais_ingestion, name, empty)
    monkeypatch.setattr(ais_ingestion, "_handle_position_report", AsyncMock())
    monkeypatch.setattr(ais_ingestion, "note_identity", lambda mmsi, imo, name, seen: numbers.append(imo))
    return numbers


@pytest.mark.parametrize("source", [_aisstream, _digitraffic, _barentswatch, _openwaters])
@pytest.mark.parametrize("sent, stored", [(921525600, 9215256), (921525700, 921525700)])
async def test_every_source_is_read_the_same_way(noted, source, sent, stored):
    await ais_ingestion._handle_static_data(source(sent), "ShipStaticData")
    assert ais_ingestion._vessel_batch[MMSI]["imo"] == stored
    assert noted == [stored]
    assert (stored in ais_ingestion._imo_to_active_mmsi) == (stored == 9215256)
