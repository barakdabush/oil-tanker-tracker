"""Event types use only the meetings close in time to each event."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import sts_classification, sts_evidence
from app.types.sts import CargoAssessment

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
BARGE, FIRST_TANKER = 1, 10


def _event(partner, days_ago, lat=1.3):
    return SimpleNamespace(
        vessel_a_mmsi=BARGE, vessel_b_mmsi=partner, start_time=NOW - timedelta(days=days_ago), status="detected",
        lat=lat, lon=103.5,
    )


@pytest.mark.asyncio
async def test_old_meetings_do_not_make_a_ship_a_barge(monkeypatch):
    recent = [_event(FIRST_TANKER + i, i) for i in range(3)]
    lone = _event(20, 200)
    ships = {BARGE: ("BARGE", 5_000.0), **{m: (f"T{m}", 50_000.0) for m in (10, 11, 12, 20)}}
    history = AsyncMock(return_value=[*recent, lone])
    monkeypatch.setattr(sts_classification, "_history", None)
    monkeypatch.setattr(sts_classification, "load_valid_sts_events", history)
    monkeypatch.setattr(sts_classification, "_load_ships", AsyncMock(return_value=ships))

    unknown = CargoAssessment("unknown")
    flows = await sts_classification.classify_events(MagicMock(), [recent[0], lone], [unknown, unknown])
    assert [flow.kind for flow in flows] == ["fuel_supply", "small_visit"]

    await sts_classification.classify_events(MagicMock(), [recent[0]], [unknown])
    assert history.await_count == 1  # The history is reused, not read again for each request


@pytest.mark.asyncio
@pytest.mark.parametrize("last_lat, kind", [(1.32, "storage"), (1.4, "small_visit")])
async def test_parked_storage_counts_only_visits_at_the_same_spot(monkeypatch, last_lat, kind):
    visits = [_event(10, 0), _event(11, 3), _event(12, 6, lat=last_lat)]
    ships = {BARGE: ("GIANT", 299_000.0), **{m: (f"T{m}", 6_000.0) for m in (10, 11, 12)}}
    monkeypatch.setattr(sts_classification, "_history", None)
    monkeypatch.setattr(sts_classification, "load_valid_sts_events", AsyncMock(return_value=visits))
    monkeypatch.setattr(sts_classification, "_load_ships", AsyncMock(return_value=ships))
    [flow] = await sts_classification.classify_events(MagicMock(), visits[:1], [CargoAssessment("unknown")])
    assert flow.kind == kind


@pytest.mark.asyncio
async def test_backfill_fills_evidence_but_not_status(monkeypatch):
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    old = SimpleNamespace(id=1, start_time=start, vessel_a_mmsi=1, vessel_b_mmsi=2, status="detected", confidence=0.4, cargo_transfer=None)
    orphan = SimpleNamespace(id=2, start_time=start, vessel_a_mmsi=1, vessel_b_mmsi=99, status="detected", confidence=0.4, cargo_transfer=None)
    assess = AsyncMock(side_effect=lambda _s, event, *_: setattr(event, "cargo_transfer", "confirmed") or set())
    monkeypatch.setattr(sts_evidence, "join_repeat_meetings", AsyncMock())
    monkeypatch.setattr(sts_evidence, "load_meeting_book", AsyncMock())
    monkeypatch.setattr(sts_evidence, "_recent_unconfirmed", AsyncMock(return_value=[]))
    monkeypatch.setattr(sts_evidence, "assess_event", assess)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [old, orphan]
    session = MagicMock(execute=AsyncMock(return_value=result))
    session.get = AsyncMock(side_effect=lambda _m, mmsi: None if mmsi == 99 else object())

    assert await sts_evidence.refresh_evidence(session) == 0
    assert (old.cargo_transfer, old.status, old.confidence) == ("confirmed", "detected", 0.4)
    assert orphan.cargo_transfer == "unknown"
