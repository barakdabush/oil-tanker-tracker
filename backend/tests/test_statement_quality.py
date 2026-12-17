"""Data-quality fixes found by checking live statements (Dec 2026)."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

from app.statements import sense
from app.statements.catalog import get_catalog
from app.statements.extractor import clean_text, extract_statements, is_junk_quote, tidy_article
from app.statements.ingestor import REPEAT_WINDOW, merge_repeats
from app.statements.sense import CHECK_TOLERANCE, Sense, SentimentModel

OIL = get_catalog(("oil_geopolitics",))
IL = get_catalog(("israel_politics",))


# ── 1. Web-page leftovers and the repeated headline ────────────────────────


def test_entities_are_decoded():
    assert clean_text("Iran says tanker hit &amp;nbsp;&amp;nbsp; Reuters") == "Iran says tanker hit Reuters"
    assert clean_text("a&nbsp;&nbsp;b") == "a b"


def test_summary_that_repeats_the_headline_is_dropped():
    title = "Iran says oil tanker caught fire"
    assert tidy_article(title, f"{title}&nbsp;&nbsp; Reuters") == (title, "")
    assert tidy_article(title, "Crew evacuated.") == (title, "Crew evacuated.")


def test_news_feed_article_gives_one_clean_statement():
    title = "Iran says two oil tankers hit naval mines in Strait of Hormuz"
    out = extract_statements(title, f"{title}&amp;nbsp;&amp;nbsp; Reuters", OIL)
    assert len(out) == 1
    assert "nbsp" not in out[0].quote and "&" not in out[0].quote


# ── 3. Junk quotes ──────────────────────────────────────────────────────────


def test_junk_quotes():
    for q in ("report", "Report", "5 outlets compared", "Infantino", "Iran FM Araghchi"):
        assert is_junk_quote(q, OIL), q
    for q in ("Trump threatens veto", "essentially won the war"):
        assert not is_junk_quote(q, OIL), q
    assert not is_junk_quote("מוכנים לבחירות", IL)


def test_trailing_report_is_not_the_quote():
    out = extract_statements(
        "Trump rejects Iran proposal, expects renewed bombing after midterms: report",
        "Trump rejects Iran proposal, expects renewed bombing after midterms: report&amp;nbsp;&amp;nbsp; KATU",
        OIL,
    )
    assert [s.quote for s in out] == ["Trump rejects Iran proposal, expects renewed bombing"]


# ── 4. Negation in English sentiment ────────────────────────────────────────


def test_negated_deal_is_not_positive():
    for title in (
        "Trump Says He Will No Longer Pursue Any Deal With Iran",
        "Trump says he’s not looking for a deal",
    ):
        (st,) = extract_statements(title, None, OIL)
        assert st.stance < 0, title


# ── 6. Speaker mistakes ─────────────────────────────────────────────────────


def test_name_inside_an_actor_is_no_verb():
    # "United States" must not read as India "states" something.
    assert extract_statements("The Oil Policies of India are Torn Between the United States and Russia", None, OIL) == []


def test_name_after_says_must_be_the_speaker_not_an_object():
    out = extract_statements(
        "'Not in major combat operations': Vance rules out wider Iran war, says final call rests with Trump", None, OIL
    )
    assert all(s.speaker != "donald-trump" for s in out)
    (st,) = extract_statements("Iran will respond to any attack, says Araghchi", None, OIL)
    assert st.speaker == "abbas-araghchi"


# ── 2. Repeats on later days merge ──────────────────────────────────────────


class _NoStoredRows:
    async def execute(self, _query):
        class _R:
            def all(self):
                return []

        return _R()


def _row(key, when, dedup):
    return {"quote_key": key, "said_at": when, "dedup_key": dedup, "mention_count": 1}


def test_repeats_within_the_window_merge_into_the_earliest():
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = [
        _row("a", t0 + timedelta(days=2), "d2"),
        _row("a", t0, "d0"),
        _row("a", t0 + REPEAT_WINDOW + timedelta(days=5), "d9"),  # said again later: a new statement
        _row("b", t0, "b0"),
    ]
    out = asyncio.run(merge_repeats(_NoStoredRows(), rows))
    got = sorted((r["dedup_key"], r["mention_count"]) for r in out)
    assert got == [("b0", 1), ("d0", 2), ("d9", 1)]


# ── 5. Sentiment model self-check ───────────────────────────────────────────


def _model_with(checks, scores):
    m = object.__new__(SentimentModel)
    m.checks = checks
    m.score = lambda texts: [scores[t] for t in texts]
    return m


def test_model_check_passes_and_fails():
    checks = [{"text": "a", "label": "negative", "sentiment": -0.97}, {"text": "b", "label": "positive", "sentiment": 1.0}]
    good = _model_with(checks, {"a": Sense(-0.9, "negative", "m"), "b": Sense(0.99, "positive", "m")})
    assert good.self_check() == []
    garbled = _model_with(checks, {"a": Sense(-0.01, "neutral", "m"), "b": Sense(1.0 - CHECK_TOLERANCE - 0.1, "positive", "m")})
    assert len(garbled.self_check()) == 2
    assert _model_with([], {}).self_check()  # an old build without checks is refused


def test_refused_model_is_not_retried(tmp_path, monkeypatch):
    (tmp_path / "model.onnx").write_bytes(b"x")
    (tmp_path / "sense.json").write_text(json.dumps({"name": "m", "languages": ["he"], "labels": ["negative", "positive"]}))
    monkeypatch.setattr(sense.settings, "STATEMENTS_SENTIMENT_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(sense, "_refused", "failed its check sentences")
    assert asyncio.run(sense.upgrade_with_model()) == {"statements": 0, "pending": False, "reason": "model refused"}
