"""A deadweight that belongs to another ship of the same name is refused, and removed where it is stored."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import ais_ingestion
from app.services.hormuz_now_ingestion import parse_hormuz_snapshot, synthetic_mmsi_for_hormuz_id
from app.services.vessel_dedup_audit import _backfill_winner_metadata
from app.services.vessel_registry_fetcher import changes_for_vessel
from app.utils.cargo import contradicts_hull, estimate_dwt_from_dimensions
from app.utils.vessel_registry import RegistryEntry

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
BARGE = 244830512


@pytest.mark.parametrize(
    "dwt, length, beam, wrong",
    [
        (54_707, 135, 18, True),  # MONARCH: a Dutch barge with the figure of a 226 m tanker
        (107_574, 85, 10, True),
        (47_087, 42, 10, True),  # Too small a ship for a size estimate
        (3_498, 202, None, True),
        (54_707, 226, 32, False),
        (1_266, 68, 30, False),  # The beam is a typing error, the deadweight fits the length
        (3_337, 46, None, False),
        (54_707, None, None, False),
        (113_100, None, 44, False),  # SIERRA: no length is known
        (None, 135, 18, False),
    ],
)
def test_contradicts_hull(dwt, length, beam, wrong):
    assert contradicts_hull(dwt, length, beam) is wrong


def _ship(**fields):
    ship = dict(name="NILE", length=228.0, beam=33.0, dwt=7_112.0, dwt_source="hormuz_now", is_gas_carrier=None,
                max_draft=None, registered_draft=None, tanker_type=None, tanker_type_source=None, last_seen=None,
                mmsi=311000001, is_other_ship=None)
    return SimpleNamespace(**(ship | fields))


def test_wrong_deadweight_is_removed_and_a_fitting_one_from_the_register_used():
    entry = RegistryEntry(9280586, "Oil tanker", None, 41_503)
    changes = changes_for_vessel(_ship(), entry)
    assert (changes["dwt"], changes["dwt_source"]) == (72_600, "gross_tonnage")
    changes = changes_for_vessel(_ship(), None)
    assert (changes["dwt"], changes["dwt_source"]) == (estimate_dwt_from_dimensions(228.0, 33.0), None)


@pytest.mark.parametrize("source", ["hormuz_now", "gross_tonnage", None])
def test_a_type_guessed_from_the_wrong_deadweight_goes_too(source):
    ship = _ship(name="ODESSA", length=85.0, beam=11.0, dwt=162_090.0, dwt_source=source,
                 tanker_type="crude", tanker_type_source="size")
    changes = changes_for_vessel(ship, None)
    assert (changes["dwt_source"], changes["tanker_type"]) == (None, None)
    assert changes["dwt"] < 5_000


def test_ship_too_small_for_a_guess_keeps_no_deadweight():
    assert changes_for_vessel(_ship(length=42.0, beam=10.0, dwt=47_087.0), None)["dwt"] is None


def test_registered_deadweight_stays_when_the_ais_size_is_wrong():
    ship = _ship(name="SENEGAL PROSPERITY", length=16.0, beam=6.0, dwt=320_780.0, dwt_source="registry")
    entry = RegistryEntry(9532757, "Oil tanker", 320_780, 161_273)
    for found in (entry, None):
        changes = changes_for_vessel(ship, found) or {}
        assert changes.get("dwt", ship.dwt) == 320_780 and changes.get("dwt_source", "registry") == "registry"


@pytest.fixture
def barge(monkeypatch):
    for cache in ("_vessel_name_to_mmsi", "_known_lengths", "_known_beams", "_known_dwts", "_last_trusted_positions",
                  "_last_real_ais_positions", "_synthetic_name_to_mmsi", "_real_mmsi_names", "_known_flags"):
        monkeypatch.setattr(ais_ingestion, cache, {})
    ais_ingestion._register_real_vessel_name("MONARCH", BARGE)


def _feed(**fields):
    return {"ext_id": "314683", "name": "MONARCH", "lat": 25.3503, "lon": 56.5528, "length": 226.0,
            "dwt": 54_707.0, "flag": None, "timestamp": NOW} | fields


@pytest.mark.parametrize("flag", [None, "VN"])
def test_a_shared_name_alone_is_no_match(barge, flag):
    assert ais_ingestion._resolve_hormuz_mmsi(_feed(flag=flag), {}) == synthetic_mmsi_for_hormuz_id("314683")


def test_no_match_when_the_size_contradicts_the_deadweight(barge):
    ais_ingestion._known_lengths[BARGE], ais_ingestion._known_beams[BARGE] = 135.0, 18.0
    ais_ingestion._last_trusted_positions[BARGE] = {"lat": 25.8, "lon": 56.5, "time": NOW, "source": "aishub"}
    feed = _feed(flag="NL", length=None)
    assert ais_ingestion._resolve_hormuz_mmsi(feed, {}) == synthetic_mmsi_for_hormuz_id("314683")
    assert ais_ingestion._resolve_hormuz_mmsi(feed | {"dwt": 9_000.0}, {}) == BARGE


def test_feed_row_that_contradicts_itself_loses_its_deadweight():
    fields = ["id", "name", "lat", "lon", "category", "type", "length", "dwt", "ageMin"]
    rows = [["1", "ALSAADA", 25.4, 55.4, "tanker", "Oil Products Tanker", 202, 3_498, 1],
            ["2", "MONARCH", 25.3, 56.5, "tanker", "Chemical Tanker", 226, 54_707, 1]]
    assert [r["dwt"] for r in parse_hormuz_snapshot({"fields": fields, "rows": rows})] == [None, 54_707.0]


def test_merging_duplicates_does_not_copy_a_deadweight_that_cannot_fit():
    winner = SimpleNamespace(mmsi=BARGE, flag="NL", length=135.0, beam=18.0, dwt=None, tanker_type=None)
    loser = SimpleNamespace(mmsi=990111111, flag="NL", length=None, dwt=54_707.0, dwt_source="hormuz_now", tanker_type=None)
    _backfill_winner_metadata(winner, loser)
    assert winner.dwt is None
    loser.dwt = 9_000.0
    _backfill_winner_metadata(winner, loser)
    assert (winner.dwt, winner.dwt_source) == (9_000.0, "hormuz_now")
