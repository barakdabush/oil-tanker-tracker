"""Find Hebrew politicians who are not in the packs yet, by their title.

Hebrew headlines name politicians with a title in front: "ח"כ שיקלי מודיע…", "השר גינזבורג
מכחול לבן: …", "חברת הכנסת אפרת רייטן". This module finds the title, then reads the name
after it and stops at the first word that is not part of a name (a verb, a common word,
"from/to + a known party or person", punctuation).

Names found here are never used directly: they become *pending* candidates
(``actor_candidates``) that a person approves (with the name corrected if needed) or
declines in the Statements tab. Only approved names are matched in statements.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.statements.catalog import Catalog
from app.statements.extractor import find_actor_mentions

# Titles that come right before a person's name.
_TITLE_RE = re.compile(
    r"(?<![\w\"״'])(?:[וש]|כש)?"
    r"(?P<title>"
    r"חבר(?:ת)? הכנסת|ח[\"״]כ|חה[\"״]כ|"
    r"סגנ(?:ית|ן) (?:ה)?שר(?:ה|ת)?|"
    r"השר(?:ה)?|שר(?:ת)?(?= ה)"   # bare "שרה" is also a first name (Sara); "שר"/"שרת" need a ministry
    r")(?![\w\"״])"
)
# "שר האוצר X", "השר לביטחון לאומי X": the post between the title and the name.
_MINISTRY_FIRST_RE = re.compile(r"^(?:ה|ל)[\u05d0-\u05ea]{2,}$")
MINISTRY_TAIL = {
    "לאומי", "פנים", "הפנים", "ירושלים", "הנגב", "והגליל", "האסטרטגיים", "התפוצות", "המודיעין",
    "החברתי", "האזורי", "הדיגיטלית", "הפריפריה", "הגליל", "והפריפריה", "המדע", "והטכנולוגיה",
    "והספורט", "והתרבות", "הגנת", "הסביבה", "חברתיים", "וההשכלה", "בשיתוף", "האזרחי",
}
# Words that end a name: verbs common in headlines, function words, posts and adjectives.
STOP_WORDS = {
    "על", "נגד", "של", "את", "עם", "כי", "לא", "אינו", "אינה", "הוא", "היא", "הם", "גם", "רק", "כבר",
    "לשעבר", "בעבר", "מול", "אחרי", "לפני", "בזמן", "אבל", "או", "אם", "כל", "זה", "זו", "זאת", "יש",
    "אין", "היה", "הייתה", "היום", "אתמול", "מחר", "עכשיו", "שוב", "בכנסת", "בממשלה", "בראיון",
    "מודיע", "מודיעה", "הודיע", "הודיעה", "מבהיר", "מבהירה", "הבהיר", "הבהירה", "קורא", "קוראת",
    "קרא", "קראה", "טוען", "טוענת", "טען", "טענה", "חושף", "חושפת", "תומך", "תומכת", "מתנגד",
    "מתנגדת", "יצביע", "תצביע", "הצביע", "הצביעה", "פורש", "פורשת", "מתפטר", "מתפטרת", "התפטר",
    "משבח", "משבחת", "דחה", "דחתה", "יזכה", "תזכה", "נפגש", "נפגשה", "ביקר", "ביקרה", "מגיע",
    "מגיעה", "החליט", "החליטה", "מחליט", "מבקש", "מבקשת", "ביקש", "ביקשה", "נלחם", "נלחמת",
    "שוקל", "שוקלת", "מסביר", "מסבירה", "הסביר", "הסבירה", "פנה", "פנתה", "פונה", "צייץ", "צייצה",
    "כתב", "כתבה", "כותב", "כותבת", "נאם", "נאמה", "הגיש", "הגישה", "מגיש", "מגישה", "נחקר", "נחקרה",
    "הגרוע", "הטוב", "הבא", "הבאה", "הנוכחי", "הנוכחית", "החדש", "החדשה", "הבכיר", "הבכירה", "לשעבר", "המיועד", "המיועדת", "הממונה",
    "בממשלת", "בכיר", "בכירה", "לשר", "לשרה", "השר", "השרה", "ח\"כ", "ח״כ", "עצמו", "עצמה",
}
# Common Israeli first names: after one of these the next word is the surname.
FIRST_NAMES = set("""
אבי אביגדור אביחי אבירם אבישי אברהם אהוד אהרן אורי אורית אורנה אושרת אחמד אחמד איילת איימן אילן
אילנה איתמר איתן אלון אלי אליהו אלכס אלעד אמיר אמנון אנה אסף אסתר אפרת אריאל אריה ארנון בועז
בנימין בני בצלאל ברק גבי גדי גדעון גיל גילה גילי גלית גלעד גלי דבורה דוד דודי דן דני דניאל דנה
דרור הדס הילה זאב זהבה חגי חיים חילי חנה חנן טל טלי יאיר יגאל יהודה יואב יואל יובל יולי יוסי יוסף
יעקב יעל יפעת יצחק ירון ישראל כנרת כרמל לימור ליאת מאיר מאי מוטי מיכאל מיכל מיקי מירב מירי מנסור
מרב משה מתן נאוה נועם נחמן ניר ניצן נפתלי סטב סמי סתיו עאידה עודד עוזי עומר עופר עמיחי עמית עמרם
ענבר עידית עמר עמרי עפר פנינה צבי צחי קארין קטי קרן רוני רון רונן רותם רחל ריבי רם רפי שגיא שולי
שי שירן שלום שלמה שמחה שמעון שמואל שרן שרון שרה תמר תמנו אורית אופיר אוסמה אחמד טיבי סעיד חמד
ווליד יוליה מיקי שאשא
""".split())
# First words of two-word surnames ("בן גביר", "אבו שחאדה", "שאשא ביטון")
SURNAME_PARTS = {"בן", "בר", "אבו", "אבן", "אל", "דה", "ון", "שאשא", "בית"}
MIN_NAME_CHARS = 2
_PUNCT_END = re.compile(r"[:,;.!?)\]]$")
_QUOTE_CHARS = "\"'״׳“”‘’«»"
_HEBREW_WORD = re.compile(r"^[\u05d0-\u05ea][\u05d0-\u05ea\"״'׳-]*$")


@dataclass(frozen=True)
class TitledName:
    name: str      # as written, e.g. "עמיחי שיקלי"
    title: str     # e.g. ח"כ, השר
    start: int     # span of the name in the text
    end: int


_GENTILIC_RE = re.compile(
    r"^ה(?:צרפתי|אמריקני|אמריקאי|בריטי|גרמני|איראני|קטארי|מצרי|סעודי|טורקי|רוסי|סיני|ירדני|אמירתי|"
    r"פלסטיני|לבנוני|סורי|אוסטרי|הודי|יפני|איטלקי|ספרדי|קנדי|אוקראיני|הולנדי|בחרייני|מרוקאי|עיראקי|"
    r"אירופי|יווני|קפריסאי|פולני|הונגרי|צ'כי|אוסטרלי|ברזילאי|ארגנטינאי)(?:ת|ים|ות)?$"
)
_GLUED_QUOTE_RE = re.compile(r"^[מלבוהש]['׳]")  # "מ'ליכוד'"


def _name_word(tok: re.Match, offset: int, mentions, verbs: frozenset[str]) -> bool:
    raw = tok.group(0)
    word = _clean(raw)
    if raw[0] in _QUOTE_CHARS or not word or not _HEBREW_WORD.match(word) or len(word) < MIN_NAME_CHARS:
        return False
    if word in STOP_WORDS or word in verbs or _GENTILIC_RE.match(word) or _GLUED_QUOTE_RE.match(word):
        return False
    pos = offset + tok.start()
    return not any(m.start <= pos < m.end for m in mentions)  # "מכחול לבן", "לנתניהו"


def _clean(tok: str) -> str:
    return tok.strip(_QUOTE_CHARS).rstrip(":,;.!?)]").strip(_QUOTE_CHARS)


def _norm_title(title: str) -> str:
    return title.replace("״", '"')


def find_titled_names(text: str, catalog: Catalog, verbs: frozenset[str] = frozenset()) -> list[TitledName]:
    """Names right after a Hebrew title that are not a known actor of ``catalog``."""
    mentions = find_actor_mentions(text, catalog)
    out: list[TitledName] = []
    for tm in _TITLE_RE.finditer(text):
        title = tm.group("title")
        tokens = list(re.finditer(r"\S+", text[tm.end():]))
        i = 0
        after_ministry = False
        # Skip the ministry: "שר האוצר", "השר לביטחון לאומי", "סגן שר החוץ"
        if tokens and not title.startswith(("ח", "חבר")) and _MINISTRY_FIRST_RE.match(_clean(tokens[0].group(0))):
            is_construct = not title.startswith("ה") and not title.startswith("סגן ה")
            first = _clean(tokens[0].group(0))
            if is_construct or first.startswith("ל"):
                i = 1
                after_ministry = True
                while i < len(tokens) and _clean(tokens[i].group(0)) in MINISTRY_TAIL:
                    i += 1
        words: list[re.Match] = []
        # Hebrew has no capital letters, so a name is: a first name + surname, or one word
        # (the surname) — never longer guesses like "שר הביטחון העביר מידע".
        first = tokens[i] if i < len(tokens) else None
        if first is not None and after_ministry and _clean(first.group(0)) not in FIRST_NAMES:
            first = None  # "שר הביטחון העביר…": the post alone, no name
        if first is not None and _name_word(first, tm.end(), mentions, verbs):
            words.append(first)
            if _clean(first.group(0)) in FIRST_NAMES and not _PUNCT_END.search(first.group(0)):
                for j in (i + 1, i + 2):
                    if j >= len(tokens) or not _name_word(tokens[j], tm.end(), mentions, verbs):
                        break
                    words.append(tokens[j])
                    w = _clean(tokens[j].group(0))
                    if _PUNCT_END.search(tokens[j].group(0)) or w not in SURNAME_PARTS:
                        break  # "בן גביר", "אבו שחאדה": only those take a second surname word
        if not words:
            continue
        nxt = tokens[i + len(words)] if i + len(words) < len(tokens) else None
        if len(words) == 1 and _clean(words[0].group(0)) in FIRST_NAMES and nxt is not None and any(
            m.start <= tm.end() + nxt.start() < m.end for m in mentions
        ):
            continue  # "ח"כ יפעת שאשא ביטון": a first name before a known person's surname
        if after_ministry and len(words) < 2:
            continue
        if len(words) == 1 and _clean(words[0].group(0)) in known_surnames(catalog):
            continue  # "השר גולן": most likely Yair Golan, who is known — not a new person
        start = tm.end() + words[0].start()
        last = words[-1].group(0)
        end = tm.end() + words[-1].end() - (len(last) - len(last.rstrip(":,;.!?)]" + _QUOTE_CHARS)))
        name = " ".join(_clean(w.group(0)) for w in words)
        if len(name.replace(" ", "")) < MIN_NAME_CHARS:
            continue
        out.append(TitledName(name=name, title=_norm_title(title), start=start, end=end))
    return out


_SURNAMES_CACHE: dict[int, frozenset[str]] = {}


def known_surnames(catalog: Catalog) -> frozenset[str]:
    """Last words of the Hebrew full names of known people ("גולן" from "יאיר גולן")."""
    key = id(catalog)
    if key not in _SURNAMES_CACHE:
        _SURNAMES_CACHE[key] = frozenset(
            alias.split()[-1]
            for a in catalog.actors.values() if a.actor_type == "person"
            for alias in a.aliases
            if len(alias.split()) >= 2 and re.search(r"[\u05d0-\u05ea]", alias)
        )
    return _SURNAMES_CACHE[key]


def hebrew_verbs(catalog: Catalog) -> frozenset[str]:
    return frozenset(catalog.verbs.get("he", {}))
