"""A used-up satellite quota is expected, so it must not mark the backend as degraded."""

import logging

import httpx
import pytest

from app.services import sentinel1_sar_detector as s1


@pytest.mark.parametrize(
    "body, level", [('{"code":"ACCESS_INSUFFICIENT_PROCESSING_UNITS"}', logging.WARNING), ('{"code":"NO_ACCESS"}', logging.ERROR)]
)
def test_only_a_real_refusal_is_an_error(monkeypatch, caplog, body, level):
    monkeypatch.setattr(s1, "_CDSE_PROCESS_BACKOFF_UNTIL", 0.0)
    monkeypatch.setattr(s1, "_CDSE_PROCESS_BACKOFF_REASON", None)
    with caplog.at_level(logging.INFO):
        s1._note_process_forbidden(httpx.Response(403, text=body))
    assert [record.levelno for record in caplog.records] == [level]
    assert s1._process_api_paused()
