"""Old AI briefings repeat price forecasts that we removed. They stay stored, but nobody sees them."""

import json

from app.api.agent_intel import create_briefing, get_latest_briefing, list_briefings
from app.schemas.agent_intel import BRIEFING_CONTEXT_VERSION, BriefingCreateRequest


def _store(db, summary: str, snapshot: dict | None) -> None:
    db.execute(
        "INSERT INTO ai_market_briefings (window_days, market_bias, executive_summary, context_snapshot) "
        "VALUES (14, 'bullish', %s, %s)",
        (summary, None if snapshot is None else json.dumps(snapshot)),
    )


async def test_only_a_briefing_from_the_current_context_is_shown(db, session):
    _store(db, "5-day range $80.5-$92.8", {"prices": {"brent_usd": 90}})
    _store(db, "74% probability of a spike", None)
    _store(db, "Made by an old backend", {"context_version": None})
    _store(db, "Made from an older context", {"context_version": BRIEFING_CONTEXT_VERSION - 1})
    assert await get_latest_briefing(session) is None
    assert await list_briefings(10, session) == []

    new = BriefingCreateRequest(
        executive_summary="Brent rose 1%.", full_markdown="", context_snapshot={"context_version": BRIEFING_CONTEXT_VERSION}
    )
    await create_briefing(new, authorization=None, db=session)
    _store(db, "Posted later by an old script", {"prices": {}})

    assert (await get_latest_briefing(session)).executive_summary == "Brent rose 1%."
    assert [b.executive_summary for b in await list_briefings(10, session)] == ["Brent rose 1%."]
    db.execute("SELECT count(*) FROM ai_market_briefings")
    assert db.fetchone() == (6,)
