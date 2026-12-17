"""Narrative labels and sentence sentiment of statements."""

from app.config import settings
from app.statements.catalog import get_catalog
from app.statements.extractor import classify_narrative, extract_statements
from app.statements.sense import RULES, Sense, label_for, score_senses

CAT = get_catalog(("israel_politics",))


def _narrative(text: str) -> str:
    found = extract_statements(text, None, CAT)
    assert found, text
    return found[0].narrative


def test_narrative_from_verb():
    assert _narrative("נתניהו איים על חמאס") == "threat"
    assert _narrative("ליברמן תקף את נתניהו") == "criticism"
    assert _narrative("Lapid slams Netanyahu over budget") == "criticism"
    assert _narrative("Gantz accuses Netanyahu of sabotaging hostage deal") == "accusation"
    assert _narrative("Netanyahu warns Hezbollah") == "warning"


def test_narrative_from_words_when_verb_is_neutral():
    assert _narrative("נתניהו: חמאס ישלם מחיר כבד") == "threat"
    assert _narrative("לפיד: הממשלה חייבת להתפטר") == "demand"
    assert _narrative('בנט: כל הכבוד לחיילי צה"ל') == "praise"
    assert _narrative("גנץ: הדיווח לא נכון") == "denial"
    assert _narrative("סמוטריץ': נחזיר את החטופים הביתה") == "promise"


def test_verb_beats_words():
    # "warned" decides even though the quote also contains "must"
    assert classify_narrative("Iran must stop", CAT, "warned", "en") == "warning"


def test_plain_statement_has_default_narrative():
    assert classify_narrative("הישיבה תתקיים מחר", CAT, "אמר", "he") == "statement"


def test_rule_sentiment_without_model(monkeypatch):
    monkeypatch.setattr(settings, "STATEMENTS_SENTIMENT_MODEL_DIR", "")
    out = score_senses([("x", "he", -0.6), ("y", "en", 0.1), ("z", "he", 0.9)], model=None)
    assert [s.label for s in out] == ["negative", "neutral", "positive"]
    assert all(s.method == RULES for s in out)
    assert label_for(-0.25) == "negative" and label_for(0.24) == "neutral"


class _FakeModel:
    name = "fake-he"

    def covers(self, language):
        return language == "he"

    def score(self, texts):
        return [Sense(0.8, "positive", self.name) for _ in texts]


def test_model_used_only_for_its_languages():
    out = score_senses([("שלום", "he", -0.5), ("hello", "en", -0.5)], model=_FakeModel())
    assert (out[0].method, out[0].label) == ("fake-he", "positive")
    assert (out[1].method, out[1].label) == (RULES, "negative")


def test_negated_words_do_not_set_the_narrative():
    assert classify_narrative("'לא מתכוון להתפטר מתפקידי'", CAT, "אמר", "he") == "statement"
    assert classify_narrative("He will not resign", CAT, "says", "en") != "demand"
    # the phrase itself carries the "no"
    assert classify_narrative("לא נאפשר פגיעה בדמוקרטיה", CAT, "אמר", "he") == "promise"


def test_hebrew_criticism_words():
    assert classify_narrative("מגנים את הירי מעזה", CAT, "אמר", "he") == "criticism"
    assert classify_narrative("מוחה בחריפות נגד אמירת השר", CAT, "אמר", "he") == "criticism"
