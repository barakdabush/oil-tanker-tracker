"""Unit tests for MMSI MID validation, hormuz.now dedup rules, vessel uniqueness audit, cleanup, and smoke check."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import DBAPIError

from app.services import ais_ingestion
from app.services.hormuz_now_ingestion import is_self_sts_pair, synthetic_mmsi_for_hormuz_id
from app.services.vessel_dedup_audit import cleanup_duplicate_vessels, verify_vessel_uniqueness
from app.utils.mmsi_mid import (
    flag_from_mmsi,
    is_in_hormuz_region,
    is_mmsi_flag_compatible,
    is_plausible_tanker_aspect_ratio,
    is_valid_imo,
    normalize_flag_code,
)


def _reset_ais_ingestion_state() -> None:
    ais_ingestion._vessel_name_to_mmsi.clear()
    ais_ingestion._synthetic_name_to_mmsi.clear()
    ais_ingestion._real_mmsi_names.clear()
    ais_ingestion._imo_to_active_mmsi.clear()
    ais_ingestion._known_lengths.clear()
    ais_ingestion._known_beams.clear()
    ais_ingestion._known_dwts.clear()
    ais_ingestion._sourced_dwts.clear()
    ais_ingestion._known_flags.clear()
    ais_ingestion._known_drafts.clear()
    ais_ingestion._known_tankers.clear()
    ais_ingestion._known_non_tankers.clear()
    ais_ingestion._known_short_vessels.clear()
    ais_ingestion._pending_positions.clear()
    ais_ingestion._vessel_batch.clear()
    ais_ingestion._position_batch.clear()
    ais_ingestion._short_vessel_dim_updates.clear()
    ais_ingestion._retire_vessel_mmsis.clear()
    ais_ingestion._clear_imo_vessel_mmsis.clear()
    ais_ingestion._last_saved_positions.clear()
    ais_ingestion._last_seen_timestamps.clear()
    ais_ingestion._last_vessel_db_updates.clear()
    ais_ingestion._last_ui_updates.clear()
    ais_ingestion._last_trusted_positions.clear()
    ais_ingestion._last_real_ais_positions.clear()
    ais_ingestion._suspect_positions.clear()


def _scal_res(items: list):
    res = MagicMock()
    res.scalars.return_value.all.return_value = items
    res.all.return_value = items
    return res


def _rows_res(rows: list):
    res = MagicMock()
    res.all.return_value = rows
    res.scalars.return_value.all.return_value = rows
    return res


@asynccontextmanager
async def _nested_cm():
    yield


def test_mmsi_mid_flag_imo_and_aspect_ratio_helpers():
    assert flag_from_mmsi(620800524) == "KM"
    assert flag_from_mmsi(538003850) == "MH"
    assert flag_from_mmsi(629009828) == "GM"
    assert flag_from_mmsi(314302000) == "BB"
    assert flag_from_mmsi(268268001) == "SM"
    assert flag_from_mmsi(422000102) == "IR"
    assert flag_from_mmsi(750907000) == "GY"
    assert flag_from_mmsi(511101399) == "PW"
    assert flag_from_mmsi(996928383) is None
    assert flag_from_mmsi(123456) is None

    assert normalize_flag_code("km") == "KM"
    assert normalize_flag_code(" pa ") == "PA"
    assert normalize_flag_code("--") is None
    assert normalize_flag_code("USA") is None
    assert normalize_flag_code(None) is None

    assert is_mmsi_flag_compatible(620800524, "KM") is True
    assert is_mmsi_flag_compatible(538003850, "KM") is False
    assert is_mmsi_flag_compatible(996928383, "KM") is True
    assert is_mmsi_flag_compatible(620800524, None) is True

    # Real IMOs pass check digit; junk/all-same/invalid range fail
    # 1xxxxxx: IMOs issued after the 9xxxxxx block (KARA 1014228, PACIFIC SPIRIT 1083190)
    for valid_imo in (9211664, 9102241, 9134361, 9515163, 9235892, 1014228, 1083190):
        assert is_valid_imo(valid_imo) is True
    for bad_imo in (0, 1014227, 1234567, 1111111, 2014225, 4000002, 5555555, 9999999, 9211665, None, True):
        assert is_valid_imo(bad_imo) is False

    # Tanker aspect ratio catches hijacked foreign length/beam mismatches
    assert is_plausible_tanker_aspect_ratio(114.0, 17.0) is True
    assert is_plausible_tanker_aspect_ratio(340.0, 60.0) is True
    assert is_plausible_tanker_aspect_ratio(None, 32.0) is True
    for bad_l, bad_b in ((114.0, 52.0), (86.0, 48.0), (88.0, 44.0), (333.0, 27.0), (227.0, 17.0), (114.0, 32.0)):
        assert is_plausible_tanker_aspect_ratio(bad_l, bad_b) is False

    assert is_in_hormuz_region(25.56, 55.14) is True
    assert is_in_hormuz_region(51.90, 4.37) is False
    assert is_in_hormuz_region(None, 55.14) is False


@pytest.mark.asyncio
async def test_hormuz_rejects_mid_hijack_zainab_and_prefers_real_ais():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    # Real KM ZAINAB seen via live openwaters AIS
    ais_ingestion._register_real_vessel_name("ZAINAB", 620800524)
    ais_ingestion._known_tankers.add(620800524)
    ais_ingestion._known_lengths[620800524] = 114.0
    ais_ingestion._known_beams[620800524] = 17.0
    ais_ingestion._known_flags[620800524] = "KM"
    ais_ingestion._last_trusted_positions[620800524] = {
        "lat": 25.5643,
        "lon": 55.1357,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[620800524] = {
        "lat": 25.5643,
        "lon": 55.1357,
        "time": ts,
        "source": "openwaters:aishub",
    }

    # Previously hijacked MH vessel sitting 0m from hormuz_now point
    ais_ingestion._register_real_vessel_name("ZAINAB", 538003850)
    ais_ingestion._known_tankers.add(538003850)
    ais_ingestion._known_lengths[538003850] = 114.0
    ais_ingestion._known_beams[538003850] = 32.0
    ais_ingestion._known_flags[538003850] = "MH"
    ais_ingestion._last_trusted_positions[538003850] = {
        "lat": 25.5644,
        "lon": 55.1357,
        "time": ts,
        "source": "hormuz_now",
    }

    rec = {
        "ext_id": "6601001",
        "name": "ZAINAB",
        "lat": 25.5644,
        "lon": 55.1357,
        "speed": 0.1,
        "course": 180.0,
        "heading": 180.0,
        "ship_type": 80,
        "length": 115.0,
        "dwt": 6712.0,
        "flag": "KM",
        "destination": "SHARJAH",
        "timestamp": ts + timedelta(minutes=1),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 620800524 in ais_ingestion._vessel_batch
    assert 538003850 not in ais_ingestion._vessel_batch
    assert ais_ingestion._vessel_batch[620800524].get("flag") in (None, "KM")
    assert ais_ingestion._known_flags[620800524] == "KM"
    assert ais_ingestion._vessel_batch[620800524].get("length") is None  # real AIS length preserved


@pytest.mark.asyncio
async def test_hormuz_allows_real_ais_reflagged_shadow_tanker_maris():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    ais_ingestion._register_real_vessel_name("MARIS", 422000102)
    ais_ingestion._known_tankers.add(422000102)
    ais_ingestion._known_lengths[422000102] = 144.0
    ais_ingestion._known_beams[422000102] = 20.0
    ais_ingestion._known_flags[422000102] = "IR"
    ais_ingestion._last_trusted_positions[422000102] = {
        "lat": 25.6200,
        "lon": 56.9400,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[422000102] = {
        "lat": 25.6200,
        "lon": 56.9400,
        "time": ts,
        "source": "openwaters:aishub",
    }

    rec = {
        "ext_id": "9001",
        "name": "MARIS",
        "lat": 25.6210,
        "lon": 56.9410,
        "speed": 2.0,
        "course": 90.0,
        "heading": 90.0,
        "ship_type": 80,
        "length": 144.0,
        "dwt": 18736.0,
        "flag": "GN",
        "destination": "FUJAIRAH",
        "timestamp": ts + timedelta(minutes=2),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 422000102 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("9001") not in ais_ingestion._vessel_batch
    assert ais_ingestion._vessel_batch[422000102].get("flag") in (None, "IR")
    assert ais_ingestion._known_flags[422000102] == "IR"


@pytest.mark.asyncio
async def test_hormuz_sara_j_corrupted_ais_length_override():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    # Real PW SARA J broadcasting bogus AIS length 217m for a 7,005 DWT hull
    ais_ingestion._register_real_vessel_name("SARA J", 511101399)
    ais_ingestion._known_tankers.add(511101399)
    ais_ingestion._known_lengths[511101399] = 217.0
    ais_ingestion._known_dwts[511101399] = 7005.0
    ais_ingestion._known_flags[511101399] = "PW"
    ais_ingestion._last_trusted_positions[511101399] = {
        "lat": 25.528865,
        "lon": 55.221003,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[511101399] = {
        "lat": 25.528865,
        "lon": 55.221003,
        "time": ts,
        "source": "openwaters:aishub",
    }

    rec = {
        "ext_id": "680907",
        "name": "SARA J",
        "lat": 25.528900,
        "lon": 55.221000,
        "speed": 0.1,
        "course": 45.0,
        "heading": 45.0,
        "ship_type": 80,
        "length": 100.0,
        "dwt": 7005.0,
        "flag": "PW",
        "destination": "UAE",
        "timestamp": ts + timedelta(minutes=1),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 511101399 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("680907") not in ais_ingestion._vessel_batch


@pytest.mark.asyncio
async def test_hormuz_reuses_existing_synthetic_mmsi_neemo():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    syn_existing = 990733832
    ais_ingestion._register_synthetic_vessel_name("NEEMO", syn_existing)
    ais_ingestion._known_tankers.add(syn_existing)
    ais_ingestion._known_lengths[syn_existing] = 84.0
    ais_ingestion._known_flags[syn_existing] = "MN"
    ais_ingestion._last_trusted_positions[syn_existing] = {
        "lat": 25.40,
        "lon": 55.20,
        "time": ts,
        "source": "hormuz_now",
    }

    rec = {
        "ext_id": "1272663",
        "name": "NEEMO",
        "lat": 25.41,
        "lon": 55.20,
        "speed": 0.5,
        "course": 110.0,
        "heading": 110.0,
        "ship_type": 80,
        "length": 88.0,
        "dwt": 3500.0,
        "flag": "MN",
        "destination": "FUJAIRAH",
        "timestamp": ts + timedelta(minutes=5),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert syn_existing in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("1272663") not in ais_ingestion._vessel_batch


@pytest.mark.asyncio
async def test_hormuz_retires_superseded_synthetic_ghost_ateela2(monkeypatch):
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    syn_ghost = 990657920
    ais_ingestion._register_synthetic_vessel_name("ATEELA 2", syn_ghost)
    ais_ingestion._known_tankers.add(syn_ghost)
    ais_ingestion._known_lengths[syn_ghost] = 99.0
    ais_ingestion._known_flags[syn_ghost] = "IR"
    ais_ingestion._last_trusted_positions[syn_ghost] = {
        "lat": 25.45,
        "lon": 55.30,
        "time": ts,
        "source": "hormuz_now",
    }

    # Real AIS vessel ATEELA 2 now arrives
    ais_ingestion._register_real_vessel_name("ATEELA 2", 422044900)
    ais_ingestion._known_tankers.add(422044900)
    ais_ingestion._known_lengths[422044900] = 99.0
    ais_ingestion._known_flags[422044900] = "IR"
    ais_ingestion._last_trusted_positions[422044900] = {
        "lat": 25.46,
        "lon": 55.31,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[422044900] = {
        "lat": 25.46,
        "lon": 55.31,
        "time": ts,
        "source": "openwaters:aishub",
    }

    rec = {
        "ext_id": "657920",
        "name": "ATEELA 2",
        "lat": 25.46,
        "lon": 55.31,
        "speed": 0.2,
        "course": 270.0,
        "heading": 270.0,
        "ship_type": 80,
        "length": 99.0,
        "dwt": 5500.0,
        "flag": "IR",
        "destination": "BANDAR ABBAS",
        "timestamp": ts + timedelta(minutes=2),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 422044900 in ais_ingestion._vessel_batch
    assert syn_ghost in ais_ingestion._retire_vessel_mmsis
    assert syn_ghost not in ais_ingestion._last_trusted_positions
    assert "ATEELA2" not in ais_ingestion._synthetic_name_to_mmsi

    captured_retire: list[int] = []

    async def fake_flush(*args, retire_mmsis=(), **kwargs):
        captured_retire.extend(retire_mmsis)
        return len(args[1]), len(args[2])

    monkeypatch.setattr(ais_ingestion, "flush_vessels_and_positions", fake_flush)
    await ais_ingestion.flush_batch()
    assert captured_retire == [syn_ghost]
    assert ais_ingestion._retire_vessel_mmsis == set()


@pytest.mark.asyncio
async def test_static_data_retires_superseded_reflagged_mmsi():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)

    ais_ingestion._imo_to_active_mmsi[9235892] = 304993000
    ais_ingestion._known_tankers.add(304993000)
    ais_ingestion._register_real_vessel_name("IN", 304993000)
    ais_ingestion._last_trusted_positions[304993000] = {
        "lat": 40.84,
        "lon": 29.27,
        "time": ts,
        "source": "openwaters:aishub",
    }

    msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {
            "MMSI": 273123250,
            "ShipName": "STUZHA",
            "Source": "openwaters:udp:292546cb8e93",
        },
        "Message": {
            "ShipStaticData": {
                "UserID": 273123250,
                "Type": 80,
                "ImoNumber": 9235892,
                "Name": "STUZHA",
                "CallSign": "UBCD",
                "Dimension": {"A": 200, "B": 52, "C": 22, "D": 22},
                "Destination": "TUAPSE",
            }
        },
    }

    await ais_ingestion._handle_static_data(msg, "ShipStaticData")

    assert 304993000 in ais_ingestion._retire_vessel_mmsis
    assert 304993000 not in ais_ingestion._last_trusted_positions
    assert "IN" not in ais_ingestion._vessel_name_to_mmsi
    assert ais_ingestion._imo_to_active_mmsi[9235892] == 273123250
    assert ais_ingestion._vessel_batch[273123250]["flag"] == "RU"


@pytest.mark.asyncio
async def test_verify_vessel_uniqueness_detects_all_violation_classes_without_false_positives():
    now = datetime(2026, 12, 6, 13, 45, 0, tzinfo=timezone.utc)

    # 1. Duplicate valid IMO (STUZHA / IN)
    stuzha_a = SimpleNamespace(
        mmsi=273123250, imo=9235892, name="STUZHA", flag=None, length=252.0, beam=44.0, dwt=None,
        last_lat=40.84, last_lon=29.27, last_seen=now, last_source="openwaters:udp",
    )
    stuzha_b = SimpleNamespace(
        mmsi=304993000, imo=9235892, name="IN", flag=None, length=252.0, beam=44.0, dwt=None,
        last_lat=40.84, last_lon=29.27, last_seen=now - timedelta(hours=3), last_source="openwaters:aishub",
    )

    # 2. Zombie hormuz_now MID hijack (ZAINAB 538003850 MH != KM) next to real KM ZAINAB
    zainab_real = SimpleNamespace(
        mmsi=620800524, imo=9211664, name="ZAINAB", flag="KM", length=114.0, beam=17.0, dwt=6712.0,
        last_lat=25.5643, last_lon=55.1357, last_seen=now, last_source="openwaters:aishub",
    )
    zainab_hijack = SimpleNamespace(
        mmsi=538003850, imo=9489089, name="ZAINAB", flag="KM", length=114.0, beam=32.0, dwt=6712.0,
        last_lat=25.5644, last_lon=55.1357, last_seen=now - timedelta(minutes=10), last_source="hormuz_now",
    )

    # 3. Synthetic 990M+ duplicating real vessel with corrupted length (SARA J)
    saraj_real = SimpleNamespace(
        mmsi=511101399, imo=9438200, name="SARA J", flag="PW", length=217.0, beam=17.0, dwt=7005.0,
        last_lat=25.5288, last_lon=55.2210, last_seen=now, last_source="openwaters:aishub",
    )
    saraj_syn = SimpleNamespace(
        mmsi=990680907, imo=None, name="SARA J", flag="PW", length=100.0, beam=None, dwt=7005.0,
        last_lat=25.5289, last_lon=55.2210, last_seen=now, last_source="hormuz_now",
    )

    # 4. Synthetic-to-synthetic duplicate (NEEMO)
    neemo_a = SimpleNamespace(
        mmsi=990733832, imo=None, name="NEEMO", flag="MN", length=84.0, beam=None, dwt=3500.0,
        last_lat=25.40, last_lon=55.20, last_seen=now, last_source="hormuz_now",
    )
    neemo_b = SimpleNamespace(
        mmsi=991272663, imo=None, name="NEEMO", flag="MN", length=88.0, beam=None, dwt=3500.0,
        last_lat=25.41, last_lon=55.20, last_seen=now - timedelta(minutes=5), last_source="hormuz_now",
    )

    # 5. Close same-name proximity duplicate without IMO
    pearl_a = SimpleNamespace(
        mmsi=422111222, imo=None, name="PEARL", flag="IR", length=120.0, beam=18.0, dwt=None,
        last_lat=25.30, last_lon=56.10, last_seen=now, last_source="openwaters:aishub",
    )
    pearl_b = SimpleNamespace(
        mmsi=422111333, imo=None, name="PEARL", flag="IR", length=120.0, beam=18.0, dwt=None,
        last_lat=25.31, last_lon=56.10, last_seen=now, last_source="hormuz_now",
    )

    # Legitimate homonym pair & reflagged real-AIS tanker (MUST NOT trigger false positives)
    fortuna_eu = SimpleNamespace(
        mmsi=244111000, imo=None, name="FORTUNA", flag="NL", length=110.0, beam=14.0, dwt=None,
        last_lat=51.90, last_lon=4.40, last_seen=now, last_source="aisstream",
    )
    fortuna_hg = SimpleNamespace(
        mmsi=422222000, imo=None, name="FORTUNA", flag="IR", length=110.0, beam=14.0, dwt=None,
        last_lat=25.50, last_lon=56.50, last_seen=now, last_source="openwaters:aishub",
    )
    maris = SimpleNamespace(
        mmsi=422000102, imo=9353905, name="MARIS", flag="GN", length=144.0, beam=20.0, dwt=18736.0,
        last_lat=25.62, last_lon=56.94, last_seen=now, last_source="hormuz_now",
    )

    # 6. Phantom self-STS + legitimate offshore STS
    self_sts_zainab = SimpleNamespace(
        id=uuid.uuid4(), vessel_a_mmsi=538003850, vessel_b_mmsi=620800524,
        lat=25.5644, lon=55.1357, status="detected",
    )
    self_sts_zeus = SimpleNamespace(
        id=uuid.uuid4(), vessel_a_mmsi=244780380, vessel_b_mmsi=538012152,
        lat=25.4612, lon=55.2414, status="detected",
    )
    real_sts = SimpleNamespace(
        id=uuid.uuid4(), vessel_a_mmsi=538001111, vessel_b_mmsi=538002222,
        lat=36.45, lon=22.85, status="confirmed",
    )
    extra_sts_vessels = [
        SimpleNamespace(mmsi=244780380, name="ZEUS", imo=None, length=60.0, dwt=48539.0, flag="MH"),
        SimpleNamespace(mmsi=538012152, name="ZEUS", imo=9310692, length=173.0, dwt=48539.0, flag="MH"),
        SimpleNamespace(mmsi=538001111, name="NORDIC PRIDE", imo=9300001, length=250.0, dwt=105000.0, flag="MH"),
        SimpleNamespace(mmsi=538002222, name="NORDIC STAR", imo=9300002, length=245.0, dwt=105000.0, flag="MH"),
    ]

    maris_real_pos = SimpleNamespace(
        mmsi=422000102,
        latitude=25.62,
        longitude=56.94,
        time=now - timedelta(minutes=15),
        speed=2.0,
        course=90.0,
        source="openwaters:aishub",
    )

    db_fail = MagicMock()
    db_fail.execute = AsyncMock(
        side_effect=[
            _scal_res([
                stuzha_a, stuzha_b, zainab_real, zainab_hijack,
                saraj_real, saraj_syn, neemo_a, neemo_b,
                pearl_a, pearl_b, fortuna_eu, fortuna_hg, maris,
            ]),
            _rows_res([maris_real_pos]),
            _scal_res([self_sts_zainab, self_sts_zeus, real_sts]),
            _scal_res(extra_sts_vessels),
        ]
    )

    report = await verify_vessel_uniqueness(db_fail, active_within_hours=24)
    assert report["status"] == "FAIL"
    assert report["active_vessels_checked"] == 13
    assert report["counts"] == {
        "duplicate_imos": 1,
        "mmsi_flag_hijacks": 1,
        "synthetic_real_duplicates": 1,
        "synthetic_synthetic_duplicates": 1,
        "same_name_proximity_duplicates": 1,
        "self_sts_events": 2,
        "spoofing_sink_sts_events": 0,
        "bad_mmsi_sts_events": 0,
    }
    assert report["total_violations"] == 7
    assert report["mmsi_flag_hijacks"][0]["mmsi"] == 538003850
    assert report["synthetic_real_duplicates"][0]["synthetic_mmsi"] == 990680907
    assert report["synthetic_synthetic_duplicates"][0]["duplicate_mmsi"] == 991272663
    assert report["same_name_proximity_duplicates"][0]["duplicate_mmsi"] == 422111333
    flagged_sts_ids = {evt["id"] for evt in report["self_sts_events"]}
    assert flagged_sts_ids == {str(self_sts_zainab.id), str(self_sts_zeus.id)}

    # Clean state must return PASS with 0 violations
    db_pass = MagicMock()
    db_pass.execute = AsyncMock(
        side_effect=[
            _scal_res([zainab_real, fortuna_eu, fortuna_hg, maris]),
            _rows_res([maris_real_pos]),
            _scal_res([real_sts]),
            _scal_res(extra_sts_vessels[2:]),
        ]
    )
    clean_report = await verify_vessel_uniqueness(db_pass, active_within_hours=24)
    assert clean_report["status"] == "PASS"
    assert clean_report["total_violations"] == 0


@pytest.mark.asyncio
async def test_cleanup_duplicate_vessels_repairs_and_retires_all_classes():
    now = datetime(2026, 12, 6, 13, 45, 0, tzinfo=timezone.utc)

    def make_state():
        # Hijacked NL MONARCH with real AIS position back in Rotterdam
        monarch_hijack = SimpleNamespace(
            mmsi=244830512, imo=None, name="MONARCH", flag="VN", length=135.0, beam=18.0, dwt=54707.0,
            last_lat=25.10, last_lon=56.60, last_seen=now, last_speed=0.0, last_course=90.0,
            last_source="hormuz_now", operational_state="anchored",
        )
        # Phantom Hormuz hijack ZAINAB with no real AIS history
        zainab_hijack = SimpleNamespace(
            mmsi=538003850, imo=9489089, name="ZAINAB", flag="KM", length=114.0, beam=32.0, dwt=6712.0,
            last_lat=25.5644, last_lon=55.1357, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="hormuz_now", operational_state="idle_drifting",
        )
        zainab_real = SimpleNamespace(
            mmsi=620800524, imo=9211664, name="ZAINAB", flag="KM", length=114.0, beam=17.0, dwt=6712.0,
            last_lat=25.5643, last_lon=55.1357, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="openwaters:aishub", operational_state="anchored",
        )
        # Duplicate IMO (SU GAS)
        su_winner = SimpleNamespace(
            mmsi=629009828, imo=9134361, name="SU GAS", flag="GM", length=71.0, beam=12.0, dwt=None,
            last_lat=25.51, last_lon=55.22, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="openwaters:aishub", operational_state="anchored",
        )
        su_loser = SimpleNamespace(
            mmsi=620999435, imo=9134361, name="SU GAS", flag=None, length=71.0, beam=12.0, dwt=1271.0,
            last_lat=25.5101, last_lon=55.2201, last_seen=now - timedelta(minutes=20), last_speed=0.0,
            last_course=0.0, last_source="openwaters:aishub", operational_state="anchored",
        )
        # Corrupted length real+synthetic (SARA J)
        saraj_real = SimpleNamespace(
            mmsi=511101399, imo=9438200, name="SARA J", flag="PW", length=217.0, beam=17.0, dwt=7005.0,
            last_lat=25.5288, last_lon=55.2210, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="openwaters:aishub", operational_state="anchored",
        )
        saraj_syn = SimpleNamespace(
            mmsi=990680907, imo=None, name="SARA J", flag="PW", length=100.0, beam=None, dwt=7005.0,
            last_lat=25.5289, last_lon=55.2210, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="hormuz_now", operational_state="idle_drifting",
        )
        # Duplicate synthetic pair (NEEMO; 990733832 newer -> kept, 991272663 older -> retired)
        neemo_keep = SimpleNamespace(
            mmsi=990733832, imo=None, name="NEEMO", flag="MN", length=84.0, beam=None, dwt=3500.0,
            last_lat=25.40, last_lon=55.20, last_seen=now, last_speed=0.0, last_course=0.0,
            last_source="hormuz_now", operational_state="idle_drifting",
        )
        neemo_drop = SimpleNamespace(
            mmsi=991272663, imo=None, name="NEEMO", flag="MN", length=88.0, beam=None, dwt=3500.0,
            last_lat=25.41, last_lon=55.20, last_seen=now - timedelta(minutes=10), last_speed=0.0,
            last_course=0.0, last_source="hormuz_now", operational_state="idle_drifting",
        )
        positioned = [
            monarch_hijack, zainab_hijack, zainab_real, su_winner, su_loser,
            saraj_real, saraj_syn, neemo_keep, neemo_drop,
        ]
        real_named = [monarch_hijack, zainab_hijack, zainab_real, su_winner, su_loser, saraj_real]
        monarch_real_pos = SimpleNamespace(
            mmsi=244830512, latitude=52.30, longitude=5.02, time=now - timedelta(hours=6),
            speed=8.5, course=120.0, source="aisstream",
        )
        sts_zainab = SimpleNamespace(
            id=uuid.uuid4(), vessel_a_mmsi=538003850, vessel_b_mmsi=620800524,
            lat=25.5644, lon=55.1357, status="detected",
        )
        sts_zeus = SimpleNamespace(
            id=uuid.uuid4(), vessel_a_mmsi=244780380, vessel_b_mmsi=538012152,
            lat=25.4612, lon=55.2414, status="detected",
        )
        sts_real = SimpleNamespace(
            id=uuid.uuid4(), vessel_a_mmsi=538001111, vessel_b_mmsi=538002222,
            lat=36.45, lon=22.85, status="confirmed",
        )
        extra_sts = [
            SimpleNamespace(mmsi=244780380, name="ZEUS", imo=None, length=60.0, dwt=48539.0, flag="MH"),
            SimpleNamespace(mmsi=538012152, name="ZEUS", imo=9310692, length=173.0, dwt=48539.0, flag="MH"),
            SimpleNamespace(mmsi=538001111, name="NORDIC PRIDE", imo=9300001, length=250.0, dwt=105000.0, flag="MH"),
            SimpleNamespace(mmsi=538002222, name="NORDIC STAR", imo=9300002, length=245.0, dwt=105000.0, flag="MH"),
        ]
        return {
            "positioned": positioned,
            "real_named": real_named,
            "monarch": monarch_hijack,
            "zainab_hijack": zainab_hijack,
            "su_winner": su_winner,
            "su_loser": su_loser,
            "saraj_syn": saraj_syn,
            "neemo_keep": neemo_keep,
            "neemo_drop": neemo_drop,
            "monarch_real_pos": monarch_real_pos,
            "sts": [sts_zainab, sts_zeus, sts_real],
            "extra_sts": extra_sts,
        }

    # Dry run: computes full plan without mutations or commits
    dry_state = make_state()
    db_dry = MagicMock()
    db_dry.execute = AsyncMock(
        side_effect=[
            _scal_res(dry_state["positioned"]),
            _scal_res(dry_state["real_named"]),
            _rows_res([dry_state["monarch_real_pos"]]),
            _scal_res(dry_state["sts"]),
            _scal_res(dry_state["extra_sts"]),
        ]
    )
    db_dry.commit = AsyncMock()
    dry = await cleanup_duplicate_vessels(db_dry, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["repaired_hijacked_count"] == 2
    assert dry["retired_duplicate_imo_count"] == 1
    assert dry["retired_count"] == 1
    assert dry["retired_duplicate_synthetic_count"] == 1
    assert dry["deleted_sts_count"] == 2
    assert dry_state["monarch"].last_lat == 25.10
    assert dry_state["zainab_hijack"].last_lat == 25.5644
    db_dry.commit.assert_not_awaited()

    # Real run: exercises compressed-chunk fallback on both VesselPosition delete & ChokepointTransit update
    real_state = make_state()
    compressed_err = DBAPIError("DELETE", {}, Exception("cannot update/delete tuples in a compressed chunk"))
    t_old = now - timedelta(days=10)
    t_new = now - timedelta(hours=1)

    db_real = MagicMock()
    db_real.begin_nested = MagicMock(side_effect=_nested_cm)
    db_real.commit = AsyncMock()
    db_real.execute = AsyncMock(
        side_effect=[
            _scal_res(real_state["positioned"]),
            _scal_res(real_state["real_named"]),
            _rows_res([real_state["monarch_real_pos"]]),
            # Pass 1 for monarch (244830512): times -> bulk compressed error -> row1 compressed error, row2 ok
            _scal_res([t_old, t_new]),
            compressed_err,
            compressed_err,
            MagicMock(),
            # Pass 1 for zainab (538003850): times -> bulk delete ok
            _scal_res([t_new]),
            MagicMock(),
            # Pass 6 & 7: STSEvent query -> extra vessels -> already-retired synthetic query
            _scal_res(real_state["sts"]),
            _scal_res(real_state["extra_sts"]),
            _scal_res([]),
            # Downstream purge: AISGap delete, ChokepointTransit delete (compressed!),
            # recent ChokepointTransit delete (ok), fallback update (compressed!),
            # VesselSchedule, VesselScheduleHistory, VesselStateHistory, CargoEvent, VoyageLeg, SatelliteDetection,
            # synthetic VesselPosition bulk delete (compressed!), recent synthetic VesselPosition delete (ok!)
            MagicMock(rowcount=1),
            compressed_err,
            MagicMock(rowcount=2),
            compressed_err,
            MagicMock(rowcount=0),
            MagicMock(rowcount=0),
            MagicMock(rowcount=0),
            MagicMock(rowcount=0),
            MagicMock(rowcount=0),
            MagicMock(rowcount=0),
            compressed_err,
            MagicMock(rowcount=5),
            # STSEvent delete
            MagicMock(),
        ]
    )

    real = await cleanup_duplicate_vessels(db_real, dry_run=False)
    assert real["repaired_hijacked_count"] == 2
    assert real["retired_duplicate_imo_count"] == 1
    assert real["retired_count"] == 1
    assert real["retired_duplicate_synthetic_count"] == 1
    assert real["deleted_sts_count"] == 2
    assert real["hormuz_positions_deleted"] == 2
    assert real["hormuz_positions_skipped_compressed"] == 1

    # MONARCH restored to Rotterdam real AIS position with NL flag
    assert real_state["monarch"].last_lat == pytest.approx(52.30)
    assert real_state["monarch"].last_lon == pytest.approx(5.02)
    assert real_state["monarch"].last_source == "aisstream"
    assert real_state["monarch"].flag == "NL"
    assert real_state["monarch"].dwt is None

    # Phantom hijack ZAINAB retired with MH flag and invalid 114x32 length cleared
    assert real_state["zainab_hijack"].last_lat is None
    assert real_state["zainab_hijack"].last_lon is None
    assert real_state["zainab_hijack"].operational_state is None
    assert real_state["zainab_hijack"].flag == "MH"
    assert real_state["zainab_hijack"].length is None

    # SU GAS duplicate-IMO loser, SARA J synthetic, and NEEMO duplicate retired
    assert real_state["su_loser"].last_lat is None
    assert real_state["su_loser"].imo is None
    assert real_state["saraj_syn"].last_lat is None
    assert real_state["neemo_drop"].last_lat is None
    assert real_state["neemo_keep"].last_lat == pytest.approx(25.40)
    assert real_state["su_winner"].last_lat == pytest.approx(25.51)
    assert real_state["su_winner"].imo == 9134361

    db_real.commit.assert_awaited_once()
    assert is_self_sts_pair(244780380, 538012152, name_a="ZEUS", name_b="ZEUS") is True


def test_live_prod_smoke_check_vessel_uniqueness(monkeypatch):
    from scripts import live_prod_smoke

    monkeypatch.setattr(
        live_prod_smoke,
        "fetch_json",
        lambda url, timeout=20, retries=3: (
            200,
            {
                "status": "PASS",
                "active_vessels_checked": 2500,
                "total_violations": 0,
                "counts": {
                    "duplicate_imos": 0,
                    "mmsi_flag_hijacks": 0,
                    "synthetic_real_duplicates": 0,
                    "synthetic_synthetic_duplicates": 0,
                    "same_name_proximity_duplicates": 0,
                    "self_sts_events": 0,
                },
            },
        ),
    )
    msg = live_prod_smoke.check_vessel_uniqueness("http://example.test", 10, 1)
    assert "status=PASS" in msg and "checked=2500" in msg

    monkeypatch.setattr(
        live_prod_smoke,
        "fetch_json",
        lambda url, timeout=20, retries=3: (
            200,
            {
                "status": "FAIL",
                "active_vessels_checked": 2500,
                "total_violations": 1,
                "counts": {"mmsi_flag_hijacks": 1},
                "mmsi_flag_hijacks": [{"mmsi": 538003850, "name": "ZAINAB"}],
            },
        ),
    )
    with pytest.raises(live_prod_smoke.SmokeFailure, match="Vessel uniqueness verification FAIL"):
        live_prod_smoke.check_vessel_uniqueness("http://example.test", 10, 1)


def test_live_prod_smoke_uniqueness_grace_allows_self_heal(monkeypatch):
    from scripts import live_prod_smoke

    fail = {
        "status": "FAIL",
        "active_vessels_checked": 2500,
        "total_violations": 1,
        "counts": {"same_name_proximity_duplicates": 1},
        "same_name_proximity_duplicates": [{"name": "BELLA SKY"}],
    }
    ok = {"status": "PASS", "active_vessels_checked": 2500, "total_violations": 0, "counts": {}}
    responses = [fail, fail, ok]
    monkeypatch.setattr(live_prod_smoke, "fetch_json", lambda url, timeout=20, retries=3: (200, responses.pop(0)))
    monkeypatch.setattr(live_prod_smoke.time, "sleep", lambda s: None)
    msg = live_prod_smoke.check_vessel_uniqueness("http://example.test", 10, 1, grace_seconds=240, poll_seconds=20)
    assert "status=PASS" in msg and not responses

    # A violation that persists past the grace window still fails.
    monkeypatch.setattr(live_prod_smoke, "fetch_json", lambda url, timeout=20, retries=3: (200, fail))
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(live_prod_smoke.time, "monotonic", lambda: float(next(clock)))
    with pytest.raises(live_prod_smoke.SmokeFailure, match="same_name_proximity_duplicates"):
        live_prod_smoke.check_vessel_uniqueness("http://example.test", 10, 1, grace_seconds=240, poll_seconds=20)


@pytest.mark.asyncio
async def test_hormuz_mid_match_close_proximity_ignores_corrupted_ais_beam():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 23, 25, 0, tzinfo=timezone.utc)

    # 1. GAZELLE (314 BB, len=98, noisy AIS beam=7 -> aspect 14.0) 23m away
    ais_ingestion._register_real_vessel_name("GAZELLE", 314195000)
    ais_ingestion._known_tankers.add(314195000)
    ais_ingestion._known_lengths[314195000] = 98.0
    ais_ingestion._known_beams[314195000] = 7.0
    ais_ingestion._known_dwts[314195000] = 4980.0
    ais_ingestion._known_flags[314195000] = "BB"
    ais_ingestion._last_trusted_positions[314195000] = {
        "lat": 25.5832,
        "lon": 55.1284,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[314195000] = dict(ais_ingestion._last_trusted_positions[314195000])

    # 2. AL KHWAJA (620 KM, swapped AIS dim len=16, beam=63) 0m away
    ais_ingestion._register_real_vessel_name("AL KHWAJA", 620999702)
    ais_ingestion._known_tankers.add(620999702)
    ais_ingestion._known_lengths[620999702] = 16.0
    ais_ingestion._known_beams[620999702] = 63.0
    ais_ingestion._known_dwts[620999702] = 3020.0
    ais_ingestion._known_flags[620999702] = "KM"
    ais_ingestion._last_trusted_positions[620999702] = {
        "lat": 24.8125,
        "lon": 56.5279,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[620999702] = dict(ais_ingestion._last_trusted_positions[620999702])

    # 3. SARA J (511 PW, len=217, beam=34 vs rec_len=100 -> 100/34=2.94 < 3.6) 5m away
    ais_ingestion._register_real_vessel_name("SARA J", 511101399)
    ais_ingestion._known_tankers.add(511101399)
    ais_ingestion._known_lengths[511101399] = 217.0
    ais_ingestion._known_beams[511101399] = 34.0
    ais_ingestion._known_dwts[511101399] = 7005.0
    ais_ingestion._known_flags[511101399] = "PW"
    ais_ingestion._last_trusted_positions[511101399] = {
        "lat": 25.527825,
        "lon": 55.219953,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[511101399] = dict(ais_ingestion._last_trusted_positions[511101399])

    # 4. ZORA (649 ML, len=60, beam=20 -> aspect 3.0 < 3.6) 15m away
    ais_ingestion._register_real_vessel_name("ZORA", 649362000)
    ais_ingestion._known_tankers.add(649362000)
    ais_ingestion._known_lengths[649362000] = 60.0
    ais_ingestion._known_beams[649362000] = 20.0
    ais_ingestion._known_flags[649362000] = "ML"
    ais_ingestion._last_trusted_positions[649362000] = {
        "lat": 25.2500,
        "lon": 56.3500,
        "time": ts,
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[649362000] = dict(ais_ingestion._last_trusted_positions[649362000])

    # 5. Cross-flag distant RASHEEDA in Singapore (461 OM != GM) must still be rejected
    ais_ingestion._register_real_vessel_name("RASHEEDA", 461001013)
    ais_ingestion._known_tankers.add(461001013)
    ais_ingestion._known_lengths[461001013] = 114.0
    ais_ingestion._known_beams[461001013] = 52.0
    ais_ingestion._known_flags[461001013] = "OM"
    ais_ingestion._last_trusted_positions[461001013] = {
        "lat": 1.25,
        "lon": 104.06,
        "time": ts,
        "source": "openwaters:aishub",
    }

    tankers = [
        {
            "ext_id": "566835", "name": "GAZELLE", "lat": 25.5833, "lon": 55.1282,
            "speed": 0.1, "course": 0.0, "heading": 0.0, "ship_type": 80,
            "length": 98.0, "dwt": 4980.0, "flag": "BB", "destination": "SHARJAH",
            "timestamp": ts + timedelta(minutes=1),
        },
        {
            "ext_id": "593717", "name": "AL KHWAJA", "lat": 24.8125, "lon": 56.5279,
            "speed": 0.1, "course": 0.0, "heading": 0.0, "ship_type": 80,
            "length": 16.0, "dwt": 3020.0, "flag": "KM", "destination": "FUJAIRAH",
            "timestamp": ts + timedelta(minutes=1),
        },
        {
            "ext_id": "680907", "name": "SARA J", "lat": 25.5278, "lon": 55.2200,
            "speed": 0.1, "course": 0.0, "heading": 0.0, "ship_type": 80,
            "length": 100.0, "dwt": 7005.0, "flag": "PW", "destination": "UAE",
            "timestamp": ts + timedelta(minutes=1),
        },
        {
            "ext_id": "1183722", "name": "ZORA", "lat": 25.2501, "lon": 56.3501,
            "speed": 0.1, "course": 0.0, "heading": 0.0, "ship_type": 80,
            "length": 60.0, "dwt": None, "flag": "ML", "destination": "FUJAIRAH",
            "timestamp": ts + timedelta(minutes=1),
        },
        {
            "ext_id": "880011", "name": "RASHEEDA", "lat": 24.84, "lon": 56.51,
            "speed": 0.1, "course": 0.0, "heading": 0.0, "ship_type": 80,
            "length": 114.0, "dwt": 6612.0, "flag": "GM", "destination": "FUJAIRAH",
            "timestamp": ts + timedelta(minutes=1),
        },
    ]

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot(tankers)

    assert 314195000 in ais_ingestion._vessel_batch
    assert 620999702 in ais_ingestion._vessel_batch
    assert 511101399 in ais_ingestion._vessel_batch
    assert 649362000 in ais_ingestion._vessel_batch
    for syn_id in ("566835", "593717", "680907", "1183722"):
        assert synthetic_mmsi_for_hormuz_id(syn_id) not in ais_ingestion._vessel_batch

    assert 461001013 not in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("880011") in ais_ingestion._vessel_batch


@pytest.mark.asyncio
async def test_start_ais_ingestion_seeds_hormuz_real_ais_provenance_for_shadow_tankers(monkeypatch):
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 6, 23, 18, 0, tzinfo=timezone.utc)

    marser_row = SimpleNamespace(
        mmsi=350635000,
        imo=9031519,
        flag="HT",
        draft=11.0,
        length=224.0,
        beam=36.0,
        dwt=49242.0, dwt_source=None,
        name="MARSER",
        last_lat=24.8202,
        last_lon=56.5573,
        last_seen=ts,
        last_source="hormuz_now",
    )
    marser_real_pos = SimpleNamespace(
        mmsi=350635000,
        latitude=24.8202,
        longitude=56.5573,
        time=ts - timedelta(minutes=25),
        speed=1.0,
        course=100.0,
        source="openwaters:aishub",
    )

    seed_session = MagicMock()
    seed_session.execute = AsyncMock(
        side_effect=[
            _rows_res([marser_row]),
            _rows_res([marser_real_pos]),
        ]
    )
    seed_ctx = MagicMock()
    seed_ctx.__aenter__ = AsyncMock(return_value=seed_session)
    seed_ctx.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(ais_ingestion, "cleanup_duplicate_vessels", AsyncMock(return_value={"total_resolved": 0}))
    monkeypatch.setattr(ais_ingestion, "async_session", lambda: seed_ctx)
    monkeypatch.setattr(ais_ingestion.settings, "AIS_API_KEY", "")
    monkeypatch.setattr(ais_ingestion.settings, "OPENWATERS_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "HORMUZ_NOW_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "DIGITRAFFIC_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "BARENTSWATCH_CLIENT_ID", "")

    await ais_ingestion.start_ais_ingestion()

    assert 350635000 in ais_ingestion._last_real_ais_positions
    assert ais_ingestion._last_real_ais_positions[350635000]["source"] == "openwaters:aishub"

    rec = {
        "ext_id": "407448",
        "name": "MARSER",
        "lat": 24.8202,
        "lon": 56.5573,
        "speed": 0.2,
        "course": 90.0,
        "heading": 90.0,
        "ship_type": 80,
        "length": 224.0,
        "dwt": 49242.0,
        "flag": "HT",
        "destination": "FUJAIRAH",
        "timestamp": ts + timedelta(minutes=5),
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 350635000 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("407448") not in ais_ingestion._vessel_batch


@pytest.mark.asyncio
async def test_static_data_blocks_simultaneous_cross_ocean_imo_clone_while_retiring_local_reflag():
    _reset_ais_ingestion_state()
    now = datetime.now(timezone.utc)

    # Case A: MUSA DZHALIL active in Turkey (352002518) while cloned 8,000+ km away in Malacca (352002526)
    ais_ingestion._imo_to_active_mmsi[9766140] = 352002518
    ais_ingestion._known_tankers.update({352002518, 352002526})
    ais_ingestion._last_real_ais_positions[352002518] = {
        "lat": 40.6239,
        "lon": 28.7158,
        "time": now - timedelta(minutes=5),
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[352002526] = {
        "lat": 1.7792,
        "lon": 102.4806,
        "time": now - timedelta(minutes=1),
        "source": "openwaters:aishub",
    }

    clone_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {
            "MMSI": 352002526,
            "ShipName": "MUSA DZHALIL",
            "Source": "openwaters:aishub",
        },
        "Message": {
            "ShipStaticData": {
                "UserID": 352002526,
                "Type": 80,
                "ImoNumber": 9766140,
                "Name": "MUSA DZHALIL",
                "Dimension": {"A": 110, "B": 30, "C": 9, "D": 8},
            }
        },
    }
    await ais_ingestion._handle_static_data(clone_msg, "ShipStaticData")

    assert ais_ingestion._imo_to_active_mmsi[9766140] == 352002518
    assert 352002518 not in ais_ingestion._retire_vessel_mmsis
    assert "imo" not in ais_ingestion._vessel_batch[352002526]

    # Case B: Genuine local reflagging at the same coordinates MUST still retire the superseded MMSI
    ais_ingestion._imo_to_active_mmsi[9235892] = 304993000
    ais_ingestion._known_tankers.add(304993000)
    ais_ingestion._last_real_ais_positions[304993000] = {
        "lat": 40.84,
        "lon": 29.27,
        "time": now - timedelta(minutes=10),
        "source": "openwaters:aishub",
    }
    ais_ingestion._last_real_ais_positions[273123250] = {
        "lat": 40.84,
        "lon": 29.27,
        "time": now - timedelta(minutes=1),
        "source": "openwaters:udp",
    }

    reflag_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {
            "MMSI": 273123250,
            "ShipName": "STUZHA",
            "Source": "openwaters:udp",
        },
        "Message": {
            "ShipStaticData": {
                "UserID": 273123250,
                "Type": 80,
                "ImoNumber": 9235892,
                "Name": "STUZHA",
                "Dimension": {"A": 200, "B": 52, "C": 22, "D": 22},
            }
        },
    }
    await ais_ingestion._handle_static_data(reflag_msg, "ShipStaticData")

    assert 304993000 in ais_ingestion._retire_vessel_mmsis
    assert ais_ingestion._imo_to_active_mmsi[9235892] == 273123250
    assert ais_ingestion._vessel_batch[273123250]["imo"] == 9235892


@pytest.mark.asyncio
async def test_cleanup_duplicate_vessels_scrubs_stale_imo_from_unpositioned_clone():
    now = datetime(2026, 12, 7, 10, 20, 0, tzinfo=timezone.utc)

    def make_state():
        canonical = SimpleNamespace(
            mmsi=352002518, imo=9766140, name="MUSA DZHALIL", flag="PA",
            length=140.0, beam=17.0, dwt=None,
            last_lat=40.7388, last_lon=28.6732, last_seen=now,
            last_speed=1.7, last_course=197.1, last_source="openwaters:aishub",
            operational_state="in_transit_ballast",
        )
        # Already retired from an earlier pass (last_lat/last_lon=None) but still holding imo=9766140
        stale_clone = SimpleNamespace(
            mmsi=352002526, imo=9766140, name="MUSA DZHALIL", flag=None,
            length=140.0, beam=17.0, dwt=None,
            last_lat=None, last_lon=None, last_seen=now - timedelta(minutes=15),
            last_speed=4.1, last_course=38.1, last_source="openwaters:udp:9a649efef481",
            operational_state=None,
        )
        return canonical, stale_clone

    # Dry run detects stale IMO without mutating or committing
    canon_dry, clone_dry = make_state()
    db_dry = MagicMock()
    db_dry.execute = AsyncMock(
        side_effect=[
            _scal_res([canon_dry]),
            _scal_res([canon_dry, clone_dry]),
            _scal_res([]),
        ]
    )
    db_dry.commit = AsyncMock()
    dry = await cleanup_duplicate_vessels(db_dry, dry_run=True)
    assert dry["retired_duplicate_imo_count"] == 0
    assert dry["cleared_stale_imo_count"] == 1
    assert dry["cleared_stale_imo_vessels"][0]["cleared_mmsi"] == 352002526
    assert dry["cleared_stale_imo_vessels"][0]["canonical_mmsi"] == 352002518
    assert dry["total_resolved"] == 1
    assert clone_dry.imo == 9766140
    db_dry.commit.assert_not_awaited()

    # Real run clears stale_clone.imo and commits
    canon_real, clone_real = make_state()
    db_real = MagicMock()
    db_real.execute = AsyncMock(
        side_effect=[
            _scal_res([canon_real]),
            _scal_res([canon_real, clone_real]),
            _scal_res([]),
            _scal_res([]),  # already-retired synthetic MMSIs (none)
        ]
    )
    db_real.commit = AsyncMock()
    real = await cleanup_duplicate_vessels(db_real, dry_run=False)
    assert real["cleared_stale_imo_count"] == 1
    assert clone_real.imo is None
    assert canon_real.imo == 9766140
    db_real.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_static_data_queues_clear_imo_for_clones_and_defers_unpositioned_collisions(monkeypatch):
    _reset_ais_ingestion_state()
    now = datetime.now(timezone.utc)

    # Canonical MUSA DZHALIL active in Turkey 5 min ago
    ais_ingestion._imo_to_active_mmsi[9766140] = 352002518
    ais_ingestion._known_tankers.update({352002518, 352002526})
    ais_ingestion._last_real_ais_positions[352002518] = {
        "lat": 40.7388,
        "lon": 28.6732,
        "time": now - timedelta(minutes=5),
        "source": "openwaters:aishub",
    }

    # Case 1: Clone 352002526 has NO cached position yet (e.g. just restarted after prior retirement).
    # Must NOT retire canonical 352002518 and MUST queue clear_imo on 352002526.
    clone_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {
            "MMSI": 352002526,
            "ShipName": "MUSA DZHALIL",
            "Source": "openwaters:udp:9a649efef481",
        },
        "Message": {
            "ShipStaticData": {
                "UserID": 352002526,
                "Type": 89,
                "ImoNumber": 9766140,
                "Name": "MUSA DZHALIL",
                "Dimension": {"A": 110, "B": 30, "C": 9, "D": 8},
            }
        },
    }
    await ais_ingestion._handle_static_data(clone_msg, "ShipStaticData")

    assert ais_ingestion._imo_to_active_mmsi[9766140] == 352002518
    assert 352002518 not in ais_ingestion._retire_vessel_mmsis
    assert "imo" not in ais_ingestion._vessel_batch[352002526]
    assert 352002526 in ais_ingestion._clear_imo_vessel_mmsis

    captured_clear_imo: list[int] = []

    async def fake_flush(*args, clear_imo_mmsis=(), **kwargs):
        captured_clear_imo.extend(clear_imo_mmsis)
        return len(args[1]), len(args[2])

    monkeypatch.setattr(ais_ingestion, "flush_vessels_and_positions", fake_flush)
    await ais_ingestion.flush_batch()
    assert captured_clear_imo == [352002526]
    assert ais_ingestion._clear_imo_vessel_mmsis == set()

    # Case 2: New MMSI with buffered _pending_positions in Singapore (>500 km) -> still rejected as clone
    ais_ingestion._pending_positions[352002599] = (
        {
            "MessageType": "PositionReport",
            "MetaData": {"MMSI": 352002599, "Source": "openwaters:udp"},
            "Message": {"PositionReport": {"UserID": 352002599, "Latitude": 1.23, "Longitude": 103.93}},
        },
        "PositionReport",
    )
    far_pending_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": 352002599, "ShipName": "MUSA DZHALIL", "Source": "openwaters:udp"},
        "Message": {
            "ShipStaticData": {
                "UserID": 352002599,
                "Type": 89,
                "ImoNumber": 9766140,
                "Name": "MUSA DZHALIL",
                "Dimension": {"A": 110, "B": 30, "C": 9, "D": 8},
            }
        },
    }
    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._handle_static_data(far_pending_msg, "ShipStaticData")

    assert ais_ingestion._imo_to_active_mmsi[9766140] == 352002518
    assert 352002518 not in ais_ingestion._retire_vessel_mmsis
    assert "imo" not in ais_ingestion._vessel_batch[352002599]
    assert 352002599 in ais_ingestion._clear_imo_vessel_mmsis

    # Case 3: Genuine local reflag with buffered _pending_positions at Istanbul (0 km) -> retires prev MMSI
    ais_ingestion._pending_positions[273999001] = (
        {
            "MessageType": "PositionReport",
            "MetaData": {"MMSI": 273999001, "Source": "openwaters:udp"},
            "Message": {"PositionReport": {"UserID": 273999001, "Latitude": 40.74, "Longitude": 28.67}},
        },
        "PositionReport",
    )
    local_pending_msg = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": 273999001, "ShipName": "MUSA DZHALIL", "Source": "openwaters:udp"},
        "Message": {
            "ShipStaticData": {
                "UserID": 273999001,
                "Type": 89,
                "ImoNumber": 9766140,
                "Name": "MUSA DZHALIL",
                "Dimension": {"A": 110, "B": 30, "C": 9, "D": 8},
            }
        },
    }
    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._handle_static_data(local_pending_msg, "ShipStaticData")

    assert 352002518 in ais_ingestion._retire_vessel_mmsis
    assert ais_ingestion._imo_to_active_mmsi[9766140] == 273999001
    assert ais_ingestion._vessel_batch[273999001]["imo"] == 9766140


@pytest.mark.asyncio
async def test_start_ais_ingestion_imo_seeding_prefers_mid_flag_compatible_owner(monkeypatch):
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 7, 10, 20, 0, tzinfo=timezone.utc)

    canonical_row = SimpleNamespace(
        mmsi=352002518, imo=9766140, flag="PA", draft=3.2, length=140.0, beam=17.0, dwt=None, dwt_source=None,
        name="MUSA DZHALIL", last_lat=40.75, last_lon=28.67,
        last_seen=ts - timedelta(minutes=7), last_source="openwaters:aishub",
    )
    unflagged_clone_row = SimpleNamespace(
        mmsi=352002526, imo=9766140, flag=None, draft=3.2, length=140.0, beam=17.0, dwt=None, dwt_source=None,
        name="MUSA DZHALIL", last_lat=1.23, last_lon=103.93,
        last_seen=ts, last_source="openwaters:udp:9a649efef481",
    )

    seed_session = MagicMock()
    seed_session.execute = AsyncMock(side_effect=[_rows_res([canonical_row, unflagged_clone_row])])
    seed_ctx = MagicMock()
    seed_ctx.__aenter__ = AsyncMock(return_value=seed_session)
    seed_ctx.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(ais_ingestion, "cleanup_duplicate_vessels", AsyncMock(return_value={"total_resolved": 0}))
    monkeypatch.setattr(ais_ingestion, "async_session", lambda: seed_ctx)
    monkeypatch.setattr(ais_ingestion.settings, "AIS_API_KEY", "")
    monkeypatch.setattr(ais_ingestion.settings, "OPENWATERS_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "HORMUZ_NOW_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "DIGITRAFFIC_ENABLED", False)
    monkeypatch.setattr(ais_ingestion.settings, "BARENTSWATCH_CLIENT_ID", "")

    await ais_ingestion.start_ais_ingestion()

    assert ais_ingestion._imo_to_active_mmsi[9766140] == 352002518


@pytest.mark.asyncio
async def test_hormuz_matches_moved_tanker_with_corrupted_ais_beam_abc_sun():
    _reset_ais_ingestion_state()
    prev_ts = datetime(2026, 12, 6, 20, 18, 39, tzinfo=timezone.utc)
    curr_ts = datetime(2026, 12, 7, 15, 52, 37, tzinfo=timezone.utc)

    # Real ABC SUN (352002913 PA) with corrupted AIS beam=1.0m and length=109.0m
    ais_ingestion._register_real_vessel_name("ABC SUN", 352002913)
    ais_ingestion._known_tankers.add(352002913)
    ais_ingestion._known_lengths[352002913] = 109.0
    ais_ingestion._known_beams[352002913] = 1.0
    ais_ingestion._known_dwts[352002913] = 6822.0
    ais_ingestion._known_flags[352002913] = "PA"
    ais_ingestion._last_trusted_positions[352002913] = {
        "lat": 25.1726,
        "lon": 56.5008,
        "time": prev_ts,
        "source": "hormuz_now",
    }

    # Same vessel moved 13.56 km over 19.5h in Hormuz -> must match 352002913, not create synthetic 995632159
    rec = {
        "ext_id": "5632159",
        "name": "ABC SUN",
        "lat": 25.1839,
        "lon": 56.3666,
        "speed": 4.2,
        "course": 275.0,
        "heading": 275.0,
        "ship_type": 80,
        "length": 109.0,
        "dwt": 6822.0,
        "flag": "PA",
        "destination": "FUJAIRAH",
        "timestamp": curr_ts,
    }

    with patch.object(ais_ingestion.manager, "broadcast", new_callable=AsyncMock):
        await ais_ingestion._ingest_hormuz_now_snapshot([rec])

    assert 352002913 in ais_ingestion._vessel_batch
    assert synthetic_mmsi_for_hormuz_id("5632159") not in ais_ingestion._vessel_batch


@pytest.mark.asyncio
async def test_cleanup_retires_synthetic_duplicate_of_restored_hijacked_vessel():
    """Pass 1 restores a hijacked real vessel; it must remain an anchor for Pass 3 (issue #159)."""
    now = datetime(2026, 12, 12, 13, 0, 0, tzinfo=timezone.utc)
    monarch = SimpleNamespace(
        mmsi=244830512, imo=None, name="MONARCH", flag="VN", length=135.0, beam=18.0, dwt=54707.0,
        last_lat=25.10, last_lon=56.60, last_seen=now, last_speed=0.0, last_course=90.0,
        last_source="hormuz_now", operational_state="anchored",
    )
    syn = SimpleNamespace(
        mmsi=990111111, imo=None, name="MONARCH", flag="NL", length=135.0, beam=None, dwt=None,
        last_lat=52.3001, last_lon=5.0201, last_seen=now, last_speed=0.0, last_course=0.0,
        last_source="hormuz_now", operational_state="idle_drifting",
    )
    real_pos = SimpleNamespace(
        mmsi=244830512, latitude=52.30, longitude=5.02, time=now - timedelta(hours=1),
        speed=0.0, course=0.0, source="aisstream",
    )
    first = [_scal_res([monarch, syn]), _scal_res([monarch]), _rows_res([real_pos])]

    async def _execute(*_a, **_k):
        if first:
            return first.pop(0)
        return _scal_res([])

    db = MagicMock()
    db.begin_nested = MagicMock(side_effect=_nested_cm)
    db.execute = AsyncMock(side_effect=_execute)
    db.commit = AsyncMock()
    with patch(
        "app.services.vessel_dedup_audit._delete_hormuz_positions_for_mmsi",
        new=AsyncMock(return_value=(0, 0)),
    ):
        result = await cleanup_duplicate_vessels(db, dry_run=False)
    assert result["repaired_hijacked_count"] == 1
    assert result["retired_count"] == 1
    assert result["retired_synthetic_vessels"][0]["synthetic_mmsi"] == 990111111
    assert result["retired_synthetic_vessels"][0]["real_mmsi"] == 244830512


@pytest.mark.asyncio
async def test_hormuz_flag_mismatch_colocated_same_hull_resolves_to_real_duke_ii():
    """DUKE II (issue #159): feed flag BB vs real PA MMSI 280 m apart must not spawn a 990M+ twin."""
    _reset_ais_ingestion_state()
    prev_ts = datetime(2026, 12, 12, 16, 14, 6, tzinfo=timezone.utc)
    curr_ts = datetime(2026, 12, 12, 16, 59, 44, tzinfo=timezone.utc)
    ais_ingestion._register_real_vessel_name("DUKE II", 352001883)
    ais_ingestion._known_tankers.add(352001883)
    ais_ingestion._known_lengths[352001883] = 183.0
    ais_ingestion._known_flags[352001883] = "PA"
    ais_ingestion._last_trusted_positions[352001883] = {
        "lat": 25.3912, "lon": 56.4726, "time": prev_ts, "source": "hormuz_now",
    }
    rec = {
        "ext_id": "5159600", "name": "DUKE II", "lat": 25.3914, "lon": 56.4754,
        "speed": 0.0, "course": 0.0, "heading": 0.0, "ship_type": 80,
        "length": 183.0, "dwt": 50000.0, "flag": "BB", "destination": None, "timestamp": curr_ts,
    }
    assert ais_ingestion._resolve_hormuz_mmsi(rec, {}) == 352001883


def test_hormuz_flag_mismatch_far_same_name_stays_separate():
    _reset_ais_ingestion_state()
    ts = datetime(2026, 12, 12, 16, 0, 0, tzinfo=timezone.utc)
    ais_ingestion._register_real_vessel_name("DUKE II", 352001883)
    ais_ingestion._known_lengths[352001883] = 183.0
    ais_ingestion._last_trusted_positions[352001883] = {
        "lat": 25.50, "lon": 56.60, "time": ts, "source": "hormuz_now",
    }
    rec = {
        "ext_id": "5159600", "name": "DUKE II", "lat": 25.3914, "lon": 56.4754,
        "length": 183.0, "dwt": 50000.0, "flag": "BB", "timestamp": ts,
    }
    assert ais_ingestion._resolve_hormuz_mmsi(rec, {}) == synthetic_mmsi_for_hormuz_id("5159600")


def test_reconcile_retired_synthetics_drops_process_caches():
    _reset_ais_ingestion_state()
    syn = 990159600
    ais_ingestion._register_synthetic_vessel_name("DUKE II", syn)
    ais_ingestion._known_tankers.add(syn)
    ais_ingestion._last_trusted_positions[syn] = {
        "lat": 25.39, "lon": 56.47, "time": datetime.now(timezone.utc), "source": "hormuz_now",
    }
    assert ais_ingestion._reconcile_retired_synthetics_in_caches({syn}) == 1
    assert syn not in ais_ingestion._last_trusted_positions
    assert syn not in ais_ingestion._known_tankers
    assert "DUKE II" not in ais_ingestion._synthetic_name_to_mmsi


def test_imo_collision_log_is_rate_limited_per_pair():
    ais_ingestion._imo_collision_last_logged.clear()
    assert ais_ingestion._should_log_imo_collision(9254240, 111, 1000.0) is True
    assert ais_ingestion._should_log_imo_collision(9254240, 111, 1060.0) is False
    assert ais_ingestion._should_log_imo_collision(9254240, 222, 1060.0) is True
    later = 1000.0 + ais_ingestion._IMO_COLLISION_LOG_COOLDOWN_S + 1
    assert ais_ingestion._should_log_imo_collision(9254240, 111, later) is True


@pytest.mark.asyncio
async def test_stream_loop_resets_backoff_after_stable_session():
    import websockets

    calls = {"n": 0}
    sleeps: list[float] = []

    async def connect_fn():
        calls["n"] += 1
        if calls["n"] >= 4:
            raise asyncio.CancelledError()
        raise websockets.ConnectionClosedError(None, None)

    async def fake_sleep(d):
        sleeps.append(d)

    with patch.object(ais_ingestion.asyncio, "sleep", fake_sleep):
        # stable_seconds=0 -> every session counts as stable, so backoff never escalates
        await ais_ingestion._run_stream_loop("t", connect_fn, stable_seconds=0.0, initial_backoff=5.0)
    assert sleeps == [5.0, 5.0, 5.0]



def test_same_name_proximity_skips_clearly_different_hulls_and_new_imos():
    """Live false positive (Dec 20): two different "PACIFIC SPIRIT"s 1.7 km apart off Singapore.
    Flagging them made the cleanup retire one real ship and delete its history every 30 min."""
    from types import SimpleNamespace

    from app.services.vessel_dedup_audit import _is_same_name_proximity_pair

    def v(mmsi, imo, length, source="openwaters:udp"):
        return SimpleNamespace(mmsi=mmsi, name="PACIFIC SPIRIT", imo=imo, length=length, last_source=source)

    sg, mh = v(565709000, 9384083, 99.0), v(538011716, 1083190, 183.0)
    assert _is_same_name_proximity_pair(sg, mh, 1.7) is False
    # different IMOs alone are enough now that 1xxxxxx IMOs count as valid
    assert _is_same_name_proximity_pair(v(1, 9384083, 183.0), v(2, 1083190, 183.0), 1.7) is False
    # different lengths alone are enough when an IMO is missing
    assert _is_same_name_proximity_pair(v(1, None, 99.0), v(2, None, 183.0), 1.7) is False
    # one ship on two MMSIs (BELLA SKY, Dec 20): same hull, one IMO missing -> still a duplicate
    bella_a = SimpleNamespace(mmsi=636026184, name="BELLA SKY", imo=9337511, length=183.0, last_source="openwaters:aishub")
    bella_b = SimpleNamespace(mmsi=636028184, name="BELLA SKY", imo=None, length=183.0, last_source="openwaters:aishub")
    assert _is_same_name_proximity_pair(bella_a, bella_b, 0.023) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("has_source", "stored"), [(False, 7005.0), (True, None)])
async def test_hormuz_deadweight_replaces_our_guess_but_not_a_sourced_value(has_source, stored):
    _reset_ais_ingestion_state()
    mmsi, ts = 511101399, datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)
    ais_ingestion._register_real_vessel_name("SARA J", mmsi)
    ais_ingestion._known_tankers.add(mmsi)
    ais_ingestion._known_lengths[mmsi] = 100.0
    ais_ingestion._known_dwts[mmsi] = 6800.0
    ais_ingestion._known_flags[mmsi] = "PW"
    if has_source:
        ais_ingestion._sourced_dwts.add(mmsi)
    fix = {"lat": 25.5289, "lon": 55.2210, "time": ts, "source": "openwaters:aishub"}
    ais_ingestion._last_trusted_positions[mmsi] = dict(fix)
    ais_ingestion._last_real_ais_positions[mmsi] = dict(fix)

    await ais_ingestion._ingest_hormuz_now_snapshot([{
        "ext_id": "680907", "name": "SARA J", "lat": 25.5289, "lon": 55.2210, "speed": 0.1, "course": 45.0,
        "heading": 45.0, "ship_type": 80, "length": 100.0, "dwt": 7005.0, "flag": "PW", "destination": None,
        "timestamp": ts, "age_min": 0.0,
    }])

    vessel = ais_ingestion._vessel_batch[mmsi]
    assert vessel.get("dwt") == stored
    assert vessel.get("dwt_source") == ("hormuz_now" if stored else None)
