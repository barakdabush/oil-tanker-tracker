from datetime import datetime, timezone

import pytest

from app.statements.catalog import get_catalog
from app.statements.extractor import (
    classify_topic,
    detect_language,
    extract_statements,
    find_actor_mentions,
    parse_llm_statements,
    score_stance,
    split_segments,
    statement_dedup_key,
)

OIL = get_catalog(("oil_geopolitics",))
IL = get_catalog(("israel_politics",))


def _one(title, summary=None, catalog=OIL):
    out = extract_statements(title, summary, catalog)
    assert len(out) == 1, out
    st = out[0]
    assert st.quote in f"{title}\n{summary or ''}"  # always verbatim
    return st


# ── English, oil pack ─────────────────────────────────────────────────────


def test_speaker_and_target_from_threat_inside_market_headline():
    st = _one("Oil jumps as Trump threatens Iran with strikes over Hormuz - Reuters")
    assert (st.speaker, st.target, st.verb) == ("donald-trump", "iran", "threatens")
    assert st.stance < -0.5
    assert st.quote == "Trump threatens Iran with strikes over Hormuz"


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


def test_direct_quote_in_summary_targets_the_first_actor_named():
    out = extract_statements(
        "Brent falls 2%",
        "Rubio said on Tuesday that “sanctions on Iranian oil will remain until Tehran changes course,” adding China must stop buying.",
        OIL,
    )
    # China is named later in a separate phrase, not listed with Iran: context, not a target.
    assert {(s.speaker, s.target) for s in out} == {("marco-rubio", "iran")}
    assert all(s.is_direct_quote and s.topic == "sanctions" for s in out)


def test_abbreviation_does_not_end_a_sentence():
    assert split_segments("U.S. Treasury says Iran sanctions stay - Bloomberg News") == ["U.S. Treasury says Iran sanctions stay", "Bloomberg News"]
    st = extract_statements("U.S. Treasury says Iran sanctions stay", None, OIL)[0]
    assert (st.speaker, st.target) == ("united-states", "iran")


def test_speaker_affiliation_is_not_a_target():
    st = _one("Kremlin says Russia not seeking war with NATO")
    assert (st.speaker, st.target) == ("russia", "nato")
    assert st.stance > 0  # "not seeking war" is conciliatory, not hostile


def test_statement_without_target_is_kept():
    st = _one("OPEC says oil demand will keep growing next year")
    assert st.speaker == "opec" and st.target is None


def test_no_speech_verb_means_no_statement():
    assert extract_statements("OPEC output rises in November, survey shows", None, OIL) == []
    assert extract_statements("US strikes Houthi targets in Yemen", None, OIL) == []


def test_pronoun_us_and_common_words_are_not_actors():
    assert find_actor_mentions("Tell us what you think, fed up with shell games", OIL) == []


def test_plural_subject_verb_form():
    st = _one("Houthis threaten to resume attacks on tankers in Red Sea")
    assert st.speaker == "houthis" and st.stance < 0 and st.topic == "shipping"


def test_stance_lexicon_handles_lifting_sanctions():
    assert score_stance("Trump says he could lift sanctions on Iran", OIL) > 0
    assert score_stance("Trump says new sanctions on Iran coming", OIL) < 0


def test_topic_classification():
    assert classify_topic("tankers in the Strait of Hormuz", OIL) == "shipping"
    assert classify_topic("OPEC+ will keep output cuts", OIL) == "production"
    assert classify_topic("nothing relevant here", OIL) == "general"


# ── Israeli politics pack, English and Hebrew ────────────────────────────


def test_israeli_politics_english_headline():
    st = _one("Lapid slams Netanyahu over draft bill, calls for early elections - The Times of Israel", catalog=IL)
    assert (st.speaker, st.target) == ("yair-lapid", "benjamin-netanyahu")
    assert st.stance < -0.5


def test_one_statement_per_target():
    out = extract_statements("Herzog praises Gantz and Lapid for backing hostage deal", None, IL)
    assert [(s.speaker, s.target) for s in out] == [("isaac-herzog", "benny-gantz"), ("isaac-herzog", "yair-lapid")]
    assert all(s.stance > 0 and s.topic == "hostages" for s in out)


def test_hebrew_colon_headline():
    st = _one('נתניהו: "לפיד מנסה להפיל את הממשלה בכל מחיר" - ynet', catalog=IL)
    assert (st.speaker, st.target) == ("benjamin-netanyahu", "yair-lapid")
    assert st.is_direct_quote and st.quote == "לפיד מנסה להפיל את הממשלה בכל מחיר"
    assert st.stance < 0 and st.topic == "coalition"


def test_hebrew_verb_with_prefixed_names():
    st = _one("ולפיד הגיב לגנץ על רקע הסקרים: מוכנים לבחירות", catalog=IL)
    assert (st.speaker, st.target, st.verb) == ("yair-lapid", "benny-gantz", "הגיב")
    assert st.quote == "מוכנים לבחירות" and st.topic == "elections"


def test_hebrew_acronym_quote_marks_are_not_quotes():
    st = _one('צה"ל השיב לבן גביר: "לא נקבל הוראות מהשר"', catalog=IL)
    assert (st.speaker, st.target) == ("idf", "itamar-ben-gvir")
    assert st.quote == "לא נקבל הוראות מהשר"


def test_hebrew_hostile_verb():
    st = _one("ליברמן תקף את סמוטריץ': \"התקציב הזה הוא הפקרה של מילואימניקים\"", catalog=IL)
    assert (st.speaker, st.target) == ("avigdor-liberman", "bezalel-smotrich")
    assert st.stance < -0.5 and st.topic == "economy"


def test_language_detection():
    assert detect_language("נתניהו תקף את לפיד") == "he"
    assert detect_language("Netanyahu attacks Lapid") == "en"


def test_actors_shared_between_packs_are_merged():
    both = get_catalog(("israel_politics", "oil_geopolitics"))
    bibi = both.actors["benjamin-netanyahu"]
    assert set(bibi.domains) == {"israel_politics", "oil_geopolitics"}
    assert "נתניהו" in bibi.aliases and "Netanyahu" in bibi.aliases
    assert {"israel", "likud"} <= set(bibi.affiliations)


def test_pack_actors_are_only_matched_in_their_domain():
    assert find_actor_mentions("Ben-Gvir says", OIL) == []
    assert [m.slug for m in find_actor_mentions("Ben-Gvir says", IL)] == ["itamar-ben-gvir"]


# ── Dedup and LLM validation ──────────────────────────────────────────────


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
    out = parse_llm_statements(raw, title, None, OIL)
    assert len(out) == 1
    assert (out[0].speaker, out[0].target, out[0].quote, out[0].topic) == ("donald-trump", "iran", "Iran deal is close", "diplomacy")


@pytest.mark.parametrize("raw", ["not json", '{"foo": 1}'])
def test_llm_garbage_returns_none(raw):
    assert parse_llm_statements(raw, "t", None, OIL) is None


# ── Regressions from live headlines (Dec 2026) ────────────────────────────


@pytest.mark.parametrize(
    "catalog, headline, expected",
    [
        # "his office says" is not Trump speaking
        (IL, "Israeli PM Eisenkot to meet Trump on December 22, his office says", []),
        # ל- prefix: Netanyahu is addressed, Lapid speaks
        (IL, 'לפיד לנתניהו: "אתה כבר לא ראש הממשלה, תתחיל להתנהג בהתאם"', [("yair-lapid", "benjamin-netanyahu")]),
        # a name later in the sentence is the object, not the speaker
        (IL, "סוריה מגנה את התקיפה ומטילה על ישראל את האחריות המלאה עליה", []),
        # "X's first week:" / "השבוע הראשון של X:" is a label, not a quote
        (IL, "השבוע הראשון של איזנקוט: כך נראה השבוע הראשון", []),
        (OIL, "Iran's Araghchi: talks with Washington are constructive and serious", [("abbas-araghchi", "united-states")]),
        # one target, not every country in the sentence
        (IL, "Israel Katz claims Gadi Eisenkot prevented planned US-Israel strike on Iran", [("israel-katz", "gadi-eisenkot")]),
        # "Pro-Netanyahu mob attacks" is not Netanyahu attacking
        (IL, "Shin Bet Declines to Investigate Pro-Netanyahu Mob Attacks on Arabs", []),
        # the person, not their institution
        (IL, "Benjamin Netanyahu slammed IDF chief Eyal Zamir over Iran strike hesitation", [("benjamin-netanyahu", "eyal-zamir")]),
    ],
)
def test_live_headline_regressions(catalog, headline, expected):
    assert [(s.speaker, s.target) for s in extract_statements(headline, None, catalog)] == expected


def test_scare_quotes_are_not_the_statement():
    st = _one("Eisenkot condemns 'racist events' after riots in Jaffa", catalog=IL)
    assert st.quote == "Eisenkot condemns 'racist events'" and not st.is_direct_quote


@pytest.mark.parametrize(
    "headline, expected",
    [
        # Hebrew "X: ..." headlines that are labels, not quotes
        ('דרמה במשפט נתניהו: זו ההחלטה המסתמנת של היועמ"שית', []),
        ("ממשלת איזנקוט: כך נראה השבוע הראשון", []),
        ("לצאת לדייט עם נתניהו: המשחק שמבטיח רומנטיקה, ערפדים והזדמנות להציל את ישראל", []),
        ('בעל ניסיון, ואגרסיבי כלפי מבקרי ישראל: השגריר החדש בארה"ב', []),
        ("איזנקוט, הבהר לנתניהו: אתה כבר לא ראש הממשלה. זה נגמר", []),
        ("The new Israeli government: Good news or bad?", []),
        ("Morocco’s First Ambassador to Israel: A Shared History, a Shared Future", []),
        # passive agent is not the speaker
        ('אביו של החטוף שנורה על ידי צה"ל מאשים: "נתניהו לקח צוות של 12 אנשים לטייח ולזייף"', []),
        # real quotes: name, title + name, name + addressee
        ("איזנקוט: ניתן אישור לנקוט יד קשה נגד המפגינים הישראלים", [("gadi-eisenkot", None)]),
        ('שר הביטחון ליברמן: איילת שקד תמונה למנכ"לית משרד הביטחון', [("avigdor-liberman", "ayelet-shaked")]),
        ('רה"מ לשעבר נתניהו: "יישא באחריות למותנו אם יקרה משהו"', [("benjamin-netanyahu", None)]),
        ('איזנקוט לשגריר ארה"ב: הממשלה תילחם בטרור היהודי', [("gadi-eisenkot", "united-states")]),
        ('ישראל כ"ץ תוקף את אביגדור ליברמן: "סטירת לחי לקציני צה"ל"', [("israel-katz", "avigdor-liberman")]),
    ],
)
def test_colon_headlines_from_live_hebrew_feeds(headline, expected):
    assert [(s.speaker, s.target) for s in extract_statements(headline, None, IL)] == expected
