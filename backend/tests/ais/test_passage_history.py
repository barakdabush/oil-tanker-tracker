"""A recount that keeps failing must be seen."""

import logging

import pytest

from app.services import passage_history


@pytest.mark.asyncio
async def test_repeated_failures_become_an_error(monkeypatch, caplog):
    answers = [RuntimeError("no memory")] * 2 + [False] + [RuntimeError("no memory")] * 4 + [True]

    async def count(_self):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def no_wait(_seconds):
        pass

    monkeypatch.setattr(passage_history.PassageHistory, "count", count)
    monkeypatch.setattr(passage_history.asyncio, "sleep", no_wait)
    with caplog.at_level(logging.WARNING, logger=passage_history.__name__):
        await passage_history.PassageHistory().run_once()

    # Two failures, a wait for other data, then four failures in a row
    assert [r.levelname for r in caplog.records] == ["WARNING", "WARNING", "WARNING", "WARNING", "ERROR", "ERROR"]
