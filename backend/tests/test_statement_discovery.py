"""Finding unknown Hebrew politicians by title, and how approved ones are matched."""

import pytest

from app.statements.candidates import approved_aliases, surname_of
from app.statements.catalog import ExtraActor, get_catalog
from app.statements.discovery import find_titled_names, hebrew_verbs
from app.statements.extractor import extract_statements

CAT = get_catalog(("israel_politics",))
VERBS = hebrew_verbs(CAT)


def names(text, cat=CAT):
    return [n.name for n in find_titled_names(text, cat, hebrew_verbs(cat))]


@pytest.mark.parametrize(
    "headline, expected",
    [
        # Real headlines from May 2021
        ('ח"כ שיקלי: אצביע נגד ממשלה עם לפיד והשמאל', ["שיקלי"]),
        ("ח\"כ עמיחי שיקלי מימינה מבהיר: אצביע נגד ממשלה עם המשותפת ומרצ", ["עמיחי שיקלי"]),
        ('השר גינזבורג מכחול לבן: "חמאס קיבל מכה ניצחת"', ["גינזבורג"]),  # stops at "from Blue and White"
        ('N12 - ח"כ קארה לנתניהו: "נכשלת"', ["קארה"]),  # stops at "to Netanyahu"
        ('ח"כ שיקלי מודיע שיצביע נגד', ["שיקלי"]),  # stops at the verb
        ("רכבה של חברת הכנסת אפרת רייטן הוצת בידי פורעים ביפו", ["אפרת רייטן"]),
        ('ח״כ מיקי זוהר: קריאה אחרונה למפלגת הציונות הדתית', ["מיקי זוהר"]),
        ("ח\"כ אבי מעוז לח\"כ יאיר גולן: תן לצה\"ל לעבוד", ["אבי מעוז"]),
        # Not names
        ('נתניהו: "מוחה בחריפות נגד אמירת שר החוץ הצרפתי"', []),  # a post and a nationality
        ("שר הביטחון העביר לארה\"ב מידע מסווג", []),  # the post alone
        ("אביגדור ליברמן: איך ייראה משרד האוצר אם יהיה השר הבא?", []),
        ('הקלטות איילת שקד: "נתניהו ושרה רודנים"', []),  # שרה is a first name, not a title
        ('ח"כ מ\'ליכוד\' טען שיש עריקים', []),
        # Already known people are not candidates
        ('ח"כ יאיר לפיד: "ממשלת שינוי"', []),
        ('ח"כ יפעת שאשא ביטון: "היום אנחנו לא צריכים את התו הירוק"', []),
        ('17 פורעים נעצרו, השר גולן: "מבייש"', []),  # surname of Yair Golan: not a new person
    ],
)
def test_titled_names(headline, expected):
    assert names(headline) == expected


def test_name_spans_point_into_the_text():
    text = 'ח"כ עמיחי שיקלי: לא דרשנו'
    [n] = find_titled_names(text, CAT, VERBS)
    assert text[n.start:n.end] == "עמיחי שיקלי" and n.title == 'ח"כ'


def test_approved_aliases_avoid_bare_surnames():
    assert surname_of("עמיחי שיקלי") == "שיקלי"
    aliases = approved_aliases("עמיחי שיקלי", name_en="Amichai Chikli")
    assert "עמיחי שיקלי" in aliases and 'ח"כ שיקלי' in aliases and "השר שיקלי" in aliases
    assert "שיקלי" not in aliases and "Amichai Chikli" in aliases
    assert "סופר" in approved_aliases("סופר", match_surname=True)
    # Another known person is called Golan: only the full name may match.
    assert approved_aliases("מאי גולן", taken_surnames=frozenset({"גולן"})) == ["מאי גולן"]


def test_approved_person_is_matched_after_approval():
    extra = (ExtraActor("amichai-chikli", "Amichai Chikli", tuple(approved_aliases("עמיחי שיקלי")),
                         role="Knesset member", domains=("israel_politics",)),)
    cat = get_catalog(("israel_politics",), extra)
    found = extract_statements("ח\"כ שיקלי: אצביע נגד ממשלה עם לפיד והשמאל", "", cat)
    assert [(s.speaker, s.target) for s in found] == [("amichai-chikli", "yair-lapid")]
    assert names('ח"כ שיקלי מודיע שיצביע נגד', cat) == []  # known now: no longer a candidate
    assert get_catalog(("oil_geopolitics",), extra).actors.get("amichai-chikli") is None  # other domains unaffected


def test_database_actors_edit_and_remove_pack_actors():
    base = get_catalog(("israel_politics",))
    lapid = base.actors["yair-lapid"]
    edited = ExtraActor("yair-lapid", lapid.name, lapid.aliases + ("יו\"ר יש עתיד",), role="Opposition leader",
                        domains=("israel_politics",), affiliations=lapid.affiliations)
    cat = get_catalog(("israel_politics",), (edited,))
    assert cat.actors["yair-lapid"].role == "Opposition leader"
    assert [(s.speaker, s.target) for s in extract_statements('יו"ר יש עתיד תקף את נתניהו', "", cat)] == [
        ("yair-lapid", "benjamin-netanyahu")
    ]
    removed = ExtraActor("yair-lapid", lapid.name, lapid.aliases, domains=("israel_politics",), active=False)
    cat = get_catalog(("israel_politics",), (removed,))
    assert "yair-lapid" not in cat.actors
    assert all(s.speaker != "yair-lapid" for s in extract_statements("Lapid attacks Netanyahu", "", cat))


@pytest.mark.parametrize(
    "headline, expected",
    [
        ('השר גינזבורג מכחול לבן: "נתניהו מבין שעליו לרדת מהבמה"', [("eitan-ginzburg", "benjamin-netanyahu")]),
        ('ח"כ גינזבורג מיש עתיד: "חמאס קיבל מכה ניצחת"', [("eitan-ginzburg", "hamas")]),
        ('השר גינזבורג מחר בכנסת: "נתניהו מבין"', []),  # "מחר" (tomorrow) is not a party
    ],
)
def test_colon_headline_with_speakers_party(headline, expected):
    extra = (ExtraActor("eitan-ginzburg", "Eitan Ginzburg", ("איתן גינזבורג", "השר גינזבורג", 'ח"כ גינזבורג'),
                        domains=("israel_politics",)),)
    cat = get_catalog(("israel_politics",), extra)
    assert [(s.speaker, s.target) for s in extract_statements(headline, "", cat)] == expected
