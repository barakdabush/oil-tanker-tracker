from datetime import datetime, timezone

from app.services.statement_extractor import (
    classify_topic,
    extract_statements,
    find_actor_mentions,
    parse_llm_statements,
    score_stance,
    statement_dedup_key,
)


def _one(title, summary=None):
    out = extract_statements(title, summary)
    assert len(out) == 1, out
    return out[0]


def test_speaker_and_target_from_threat_inside_market_headline():
    st = _one("Oil jumps as Trump threatens Iran with strikes over Hormuz - Reuters")
    assert (st.speaker, st.target, st.verb) == ("donald-trump", "iran", "threatens")
    assert st.stance < -0.5
    assert st.quote == "Trump threatens Iran with strikes over Hormuz"


def test_quote_is_always_verbatim_source_text():
    title = "Trump: Iran will pay a heavy price if it closes the Strait of Hormuz"
    for st in extract_statements(title):
        assert st.quote in title


def test_colon_headline_is_attributed_to_the_speaker():
    st = _one("Trump: Iran will pay a heavy price if it closes the Strait of Hormuz")
    assert (st.speaker, st.target) == ("donald-trump", "iran")
    assert st.stance < 0


def test_longest_alias_wins_over_country_name():
    st = _one("Iran's foreign minister warns US against attack on nuclear sites")
    assert (st.speaker, st.target) == ("abbas-araghchi", "united-states")


def test_inverted_attribution_credits_speaker_not_actor_inside_quote():
    st = _one('"We will not allow Iran to have a nuclear weapon," said Netanyahu')
    assert (st.speaker, st.target) == ("benjamin-netanyahu", "iran")
    assert st.is_direct_quote and st.quote == "We will not allow Iran to have a nuclear weapon"


def test_direct_quote_in_summary_and_multiple_targets():
    out = extract_statements(
        "Brent falls 2%",
        "Rubio said on Tuesday that “sanctions on Iranian oil will remain until Tehran changes course,” adding China must stop buying.",
    )
    assert {(s.speaker, s.target) for s in out} == {("marco-rubio", "iran"), ("marco-rubio", "china")}
    assert all(s.is_direct_quote and s.topic == "sanctions" for s in out)


def test_speaker_affiliation_is_not_a_target():
    st = _one("Kremlin says Russia not seeking war with NATO")
    assert (st.speaker, st.target) == ("russia", "nato")
    assert st.stance > 0  # "not seeking war" is conciliatory, not hostile


def test_statement_without_target_is_kept():
    st = _one("OPEC says oil demand will keep growing next year")
    assert st.speaker == "opec" and st.target is None


def test_no_speech_verb_means_no_statement():
    assert extract_statements("OPEC output rises in November, survey shows") == []
    assert extract_statements("US strikes Houthi targets in Yemen") == []


def test_pronoun_us_and_common_words_are_not_actors():
    assert find_actor_mentions("Tell us what you think, fed up with shell games") == []


def test_stance_lexicon_handles_lifting_sanctions():
    assert score_stance("Trump says he could lift sanctions on Iran") > 0
    assert score_stance("Trump says new sanctions on Iran coming") < 0


def test_topic_classification():
    assert classify_topic("tankers in the Strait of Hormuz") == "shipping"
    assert classify_topic("OPEC+ will keep output cuts") == "production"
    assert classify_topic("nothing relevant here") == "general"


def test_dedup_key_merges_same_quote_same_day_only():
    t1 = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    k = statement_dedup_key("donald-trump", "iran", "Iran will pay!", t1)
    assert k == statement_dedup_key("donald-trump", "iran", "iran will pay", t2)
    assert k != statement_dedup_key("donald-trump", "iran", "Iran will pay", t3)


def test_llm_output_with_invented_quote_or_unknown_actor_is_dropped():
    title = "Trump says Iran deal is close"
    raw = (
        '{"statements": ['
        '{"speaker": "donald-trump", "target": "iran", "quote": "Iran deal is close", "topic": "diplomacy", "stance": 0.7, "confidence": 0.9},'
        '{"speaker": "donald-trump", "target": "iran", "quote": "Iran must surrender now", "stance": -0.9},'
        '{"speaker": "someone-else", "target": "iran", "quote": "Iran deal is close", "stance": 0.1}'
        "]}"
    )
    out = parse_llm_statements(raw, title, None)
    assert len(out) == 1
    assert (out[0].speaker, out[0].target, out[0].quote, out[0].topic) == ("donald-trump", "iran", "Iran deal is close", "diplomacy")


def test_llm_garbage_returns_none():
    assert parse_llm_statements("not json", "t", None) is None
    assert parse_llm_statements('{"foo": 1}', "t", None) is None


def test_plural_subject_verb_form():
    st = _one("Houthis threaten to resume attacks on tankers in Red Sea")
    assert st.speaker == "houthis" and st.stance < 0 and st.topic == "shipping"
