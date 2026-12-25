"""The one-time repair of drafts stored divided by 10."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import draft_repair
from app.services.draft_repair import Chunk
from app.services.voyage_profile import build_profile
from app.utils.cargo import DRAFT_SCALE_FIXED, DRAFT_SCALE_LEFTOVERS_END, recorded_draft_m, without_scale_error

BEFORE_FIX = DRAFT_SCALE_FIXED - timedelta(days=2)
LEFTOVER = DRAFT_SCALE_FIXED + timedelta(hours=3)


@pytest.mark.parametrize("length", [None, 0.0, 60.0, 119.0, 120.0, 135.0, 150.0, 183.0, 240.0, 274.0, 330.0])
@pytest.mark.parametrize("when", [BEFORE_FIX, LEFTOVER, DRAFT_SCALE_LEFTOVERS_END])
def test_repairing_twice_is_the_same_as_once(length, when):
    for tenths in range(1, 256):
        for stored in (tenths / 100, tenths / 10):
            once = without_scale_error(stored, when, length)
            assert once is None or without_scale_error(once, when, length) == once, (stored, once)


def test_a_draft_reads_the_same_before_and_after_the_repair():
    for length in (60.0, 135.0, 183.0, 330.0):
        for when in (BEFORE_FIX, LEFTOVER):
            for hundredths in range(1, 256):
                stored = hundredths / 100
                assert recorded_draft_m(stored, when, length) == recorded_draft_m(
                    without_scale_error(stored, when, length), when, length
                )


def test_profile_has_no_jump_on_the_day_of_the_fix():
    """V OCEAN, 330 m: 10.5 m all the time, but stored as 1.05 before the fix."""
    rows = [
        SimpleNamespace(time=when, latitude=25.4, longitude=54.8, speed=0.1, draft=draft)
        for when, draft in ((BEFORE_FIX, 1.05), (LEFTOVER, 1.05), (LEFTOVER + timedelta(days=5), 10.5))
    ]
    assert [p["draft_m"] for p in build_profile(rows, [], None, None, 330.0)] == [10.5, 10.5, 10.5]


async def test_no_step_mixes_the_time_before_and_after_the_fix(monkeypatch):
    steps = []

    async def run(sql, timeout=""):
        steps.append(sql)
        return 1

    monkeypatch.setattr(draft_repair, "_run", run)
    start = datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert await draft_repair._repair_chunk(Chunk("c", start, start + timedelta(days=1), True)) == 5
    assert "decompress_chunk" in steps[0] and "SELECT compress_chunk" in steps[-1]
    assert sum(DRAFT_SCALE_FIXED.isoformat() in s for s in steps) == 2  # the end of one step, the start of the next


async def test_a_chunk_is_packed_again_after_an_error(monkeypatch):
    calls = []

    async def run(sql, timeout=""):
        calls.append(sql)
        if sql.startswith("UPDATE"):
            raise RuntimeError("lock timeout")
        return 0

    monkeypatch.setattr(draft_repair, "_run", run)
    with pytest.raises(RuntimeError):
        await draft_repair._repair_chunk(Chunk("c", BEFORE_FIX, BEFORE_FIX + timedelta(days=1), True))
    assert "SELECT compress_chunk" in calls[-1]
