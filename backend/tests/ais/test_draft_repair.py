"""The one-time repair of drafts that were stored divided by 10, and the leak that kept producing them."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import CargoEvent, DataRepair, PortCall
from app.services import draft_repair, sts_evidence
from app.services.draft_repair import DRAFT_SCALE_FIXED, correct_draft
from app.types.data_repair import PositionChunk

BEFORE = DRAFT_SCALE_FIXED - timedelta(days=2)
AFTER = DRAFT_SCALE_FIXED + timedelta(days=2)


@pytest.mark.parametrize(
    "stored, when, length, before_fix, expected",
    [
        (1.05, BEFORE, 330.0, set(), 10.5),  # V OCEAN
        (0.2, BEFORE, 80.0, set(), 2.0),
        (1.6, BEFORE, None, set(), 16.0),  # length unknown, but every draft of that time was divided
        (2.55, BEFORE, 150.0, set(), None),  # 25.5 is "not available"
        (0.13, BEFORE, 135.0, set(), None),  # still impossible
        (1.05, AFTER, 330.0, {10.5, 18.0}, 10.5),  # the ship had not reported again yet
        (1.05, AFTER, 330.0, {18.0}, None),  # nothing shows that it was 10.5
        (1.2, AFTER, 135.0, {2.1}, None),  # an inland barge: never 12 m
        (2.0, AFTER, 80.0, {20.0}, 2.0),  # normal for a small ship
        (2.0, AFTER, None, {20.0}, 20.0),
        (2.0, AFTER, None, {2.0}, 2.0),
        (10.5, AFTER, 330.0, {10.5}, 10.5),
        (15.4, AFTER, 88.0, set(), None),
    ],
)
def test_correct_draft(stored, when, length, before_fix, expected):
    assert correct_draft(stored, when, length, before_fix) == expected


async def test_a_chunk_is_packed_again_after_an_error(monkeypatch):
    calls = []

    async def use(chunk, function, option):
        calls.append(function)

    def no_session():
        raise RuntimeError("lock timeout")

    monkeypatch.setattr(draft_repair, "_use_chunk", use)
    monkeypatch.setattr(draft_repair, "async_session", no_session)
    with pytest.raises(RuntimeError):
        await draft_repair._repair_chunk(PositionChunk("c", BEFORE, BEFORE + timedelta(days=1), True), "part")
    assert calls == ["decompress_chunk", "compress_chunk"]


async def test_results_wait_until_all_positions_are_repaired(monkeypatch):
    async def value(result):
        return result

    async def fail(*_):
        raise RuntimeError("lock timeout")

    async def not_yet():
        raise AssertionError("must not run before the positions are repaired")

    chunk = PositionChunk("c", BEFORE, BEFORE + timedelta(days=1), False)
    monkeypatch.setattr(draft_repair, "_PAUSE_S", 0)
    monkeypatch.setattr(draft_repair, "_finished_parts", lambda: value(set()))
    monkeypatch.setattr(draft_repair, "load_chunks", lambda: value([chunk]))
    monkeypatch.setattr(draft_repair, "_wait_for_a_quiet_server", lambda: value(None))
    monkeypatch.setattr(draft_repair, "_repair_chunk", fail)
    monkeypatch.setattr(draft_repair, "find_wrong_drafts_after_fix", not_yet)
    assert await draft_repair.repair_drafts() == (0, 1)


async def test_sts_events_are_not_assessed_until_the_drafts_are_repaired(monkeypatch):
    looked = []

    async def nothing(*_):
        looked.append(True)
        return []

    async def joined(_session):
        return 0

    class Session:
        finished = None

        async def get(self, model, key):
            assert (model, key) == (DataRepair, (draft_repair.NAME, "finished"))
            return self.finished

    monkeypatch.setattr(sts_evidence, "join_repeat_meetings", joined)
    monkeypatch.setattr(sts_evidence, "_recent_unconfirmed", nothing)
    monkeypatch.setattr(sts_evidence, "_never_compared", nothing)
    session = Session()
    assert await sts_evidence.refresh_evidence(session) == 0 and not looked
    session.finished = DataRepair()
    assert await sts_evidence.refresh_evidence(session) == 0 and len(looked) == 2


@pytest.mark.parametrize(
    "stored, kept",
    [
        ((None, None), True),  # never had drafts: nothing shows that it is wrong
        ((8.0, None), True),
        ((2.1, 1.2), False),  # impossible for 135 m, also when multiplied
    ],
)
async def test_only_events_that_are_shown_to_be_wrong_are_deleted(monkeypatch, stored, kept):
    async def no_drafts(self, session, calls, ships):
        return {}

    deleted = []

    class Session:
        async def get(self, model, key):
            return SimpleNamespace(mmsi=key, length=135.0, beam=20.0, dwt=None)

        async def execute(self, _query):
            pass

        async def flush(self, _rows):
            pass

        async def delete(self, row):
            deleted.append(row)

    monkeypatch.setattr(draft_repair.CargoDetector, "_call_drafts", no_drafts)
    event = CargoEvent(
        mmsi=1, port_id=1, event_type="unloading", arrival_time=AFTER, departure_time=AFTER,
        draft_arrival=stored[0], draft_departure=stored[1],
    )
    call = PortCall(mmsi=1, port_id=1, arrival_time=AFTER, departure_time=AFTER, outcome="unloading")
    assert await draft_repair._repair_calls(Session(), [(call, event)]) == (0 if kept else 1)
    assert (deleted, call.outcome) == (([], "unloading") if kept else ([event], "no_draft"))
