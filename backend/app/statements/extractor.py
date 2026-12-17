"""Rule-based "who said what about whom" extraction from headlines and summaries.

Pure functions (no DB, no network). Which actors, verbs, tone words and topics are
recognised comes from a :class:`~app.statements.catalog.Catalog` built from topic packs,
so the same code reads oil news in English and Israeli politics in Hebrew.

Pipeline for one text:
1. Split into clauses (sentences, headline separators, "as"/"after"/"על רקע" connectors).
2. Find actor mentions via the alias index (longest match wins, so
   "Iran's foreign minister" beats "Iran").
3. Find a speech verb. The speaker is the actor that ends closest before the verb;
   targets are the other actors after the verb. "Trump: Iran will pay" and
   "נתניהו: ..." headlines are read as the name saying the rest.
4. Quote = text inside quotation marks if present, else the clause. Either way it is a
   verbatim slice of the source text, never generated.
5. Score topic (keyword vote) and stance (-1 hostile .. +1 conciliatory).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from app.statements.catalog import HEBREW_RE, Catalog

MAX_SPEAKER_GAP_CHARS = 40
# Text between a name and the verb that means the name is not who is speaking:
# quote marks or sentence ends, a comma ("Trump on Dec 22, his office says"), or a
# possessive ("Netanyahu's lawyer says", "his office says", "הדובר שלו").
_GAP_BREAK_RE = re.compile(r"[.!?;:,\"“”]|['’]s\b|\b(?:his|her|their|its)\b|(?<![\w])של(?:ו|ה|הם)?(?![\w])", re.IGNORECASE)
# A name right after one of these is a place, not a speaker ("a rapper living in Israel says")
# or a target ("rockets fired from Gaza towards Israel"). Hebrew marks this with ב/מ/ל prefixes.
_PLACE_BEFORE_RE = re.compile(r"\b(?:in|into|inside|within|from|toward|towards|near|across|throughout)\s+(?:the\s+)?$", re.IGNORECASE)
# Verbs that also mean a physical attack: "IDF strikes Hamas", "צה"ל תקף ברצועה". From a state,
# army or armed group they are an act, not a statement, unless the headline quotes them.
COMBAT_VERBS = {"attacks", "attacked", "attack", "strikes", "struck", "hits", "תקף", "תקפה", "תוקף", "תוקפת", "התקיף", "תקפו"}
# Not a statement by the subject: passive "Biden urged to review", "Netanyahu told to quit";
# modal/negated "Biden needs to tell", "fails to condemn", "should say".
_PASSIVE_AFTER_RE = re.compile(r"^\s+(?:to|of|for|over)\s", re.IGNORECASE)
_NOT_SAID_BEFORE_RE = re.compile(
    r"\b(?:needs?|needed|fails?|failed|refuses?|refused|declines?|declined|wants?|asked|pressed|has|have|had|"
    r"should|must|would|could|will|won't|didn't|doesn't|did not|does not|not|never|to)\s+$",
    re.IGNORECASE,
)
_PASSIVE_VERBS = {"urged", "told", "asked", "called", "pressed", "warned", "accused", "criticized", "criticised", "slammed", "blamed", "condemned", "praised", "attacked"}
# Words between "says" and the name that make the name an object, not the speaker.
_INVERTED_GAP_BREAK_RE = re.compile(
    r"\b(?:with|to|for|by|on|about|over|against|at|into|from|is|are|was|were|will|would|has|have|had|"
    r"be|been|rests?|lies|lie|depends?|up)\b",
    re.IGNORECASE,
)
MIN_QUOTE_WORDS = 4  # shorter quoted bits are scare quotes ('racist events'), not the statement

# Quote marks. Hebrew acronyms put " (or ״) between two letters (צה"ל, ארה"ב); those are
# masked before quote detection so they never open or close a quote.
_QUOTE_RE = re.compile(r"[\"“”„]([^\"“”„]{12,400})[\"“”„]|‘([^‘’]{12,400})’")
_GERSHAYIM_RE = re.compile(r'(?<=[\u0590-\u05FF])["״](?=[\u0590-\u05FF])')
# Sentence boundary candidates, headline separators (" - Reuters", " | ynet") and semicolons.
_SEGMENT_SPLIT_RE = re.compile(r"((?<=[.!?])\s+|;\s+|\s+[-–—|]\s+|\n+)")
# A period that ends an abbreviation ("U.S.", "Mr.") is not a sentence end.
_ABBREV_END_RE = re.compile(r"(?:\b[A-Z]\.){1,3}$|\b(?:Mr|Mrs|Ms|Dr|Gen|Sen|Rep|St|Lt|Col|Maj)\.$")
_COLON_HEADLINE_RE = re.compile(r"^(?P<who>[^:]{2,60}?)\s*:\s+(?P<what>.{8,})$")


@dataclass
class ActorMention:
    slug: str
    start: int
    end: int
    text: str
    prefix: str = ""  # Hebrew one-letter prefixes glued to the name ("ל" in "לנתניהו")
    compound: bool = False  # part of "Pro-Netanyahu", "US-Israel": a modifier, not an actor

    @property
    def can_speak(self) -> bool:
        """"לנתניהו" (to), "בנתניהו" (in/at), "מנתניהו" (from) name the addressee, never the speaker."""
        return not self.compound and not any(ch in self.prefix for ch in "לבמ")


@dataclass
class ExtractedStatement:
    speaker: str
    target: Optional[str]
    quote: str
    context: str
    is_direct_quote: bool
    verb: str
    topic: str
    stance: float
    confidence: float
    narrative: str = "statement"
    extra: dict = field(default_factory=dict)


def detect_language(text: str, default: str = "en") -> str:
    letters = re.findall(r"[^\W\d_]", text or "")
    if not letters:
        return default
    hebrew = sum(1 for ch in letters if HEBREW_RE.match(ch))
    return "he" if hebrew / len(letters) > 0.3 else "en"


def find_actor_mentions(text: str, catalog: Catalog) -> list[ActorMention]:
    """All non-overlapping actor mentions in ``text``, longest alias first, in text order."""
    taken: list[tuple[int, int]] = []
    mentions: list[ActorMention] = []
    for pattern, slug in catalog.alias_index:
        for m in pattern.finditer(text):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            prefix = (m.groupdict().get("prefix") or "") if m.re.groupindex else ""
            compound = text[s - 1 : s] == "-" or text[e : e + 1] == "-"
            mentions.append(ActorMention(slug, s, e, m.group(0), prefix, compound))
    mentions.sort(key=lambda m: m.start)
    return mentions


# A friendly word right after these is the opposite: "No Iran nuke deal", "if Hamas breaks
# the ceasefire", "rejects talks", "לא יהיה הסכם", "דוחה את הפסקת האש".
_NEGATION_BEFORE_RE = re.compile(
    r"(?:\b(?:no|not|never|won't|wouldn't|cannot|can't|rejects?|rejected|rejecting|breaks?|broke|breaking|"
    r"violat\w*|without|until|refuses?|refused|opposes?|opposed|against|ends?|ended|abandon\w*|scrap\w*|"
    r"quits?|collapse\w*|sabotag\w*)"
    r"|(?<![\w])(?:לא|אין|ללא|בלי|נגד|דוחה|דחה|דחתה|מסרב\S*|הפר\S*|מפר\S*|פירוק|קריסת))"
    r"(?:\s+\S+){0,3}\s+$",  # "no longer pursue any deal", "not looking for a deal"
    re.IGNORECASE,
)


def score_stance(text: str, catalog: Catalog, verb_stance: float = 0.0, language: str = "en") -> float:
    """-1 (hostile) .. +1 (conciliatory), blending the speech verb with lexicon hits."""
    friendly_re, hostile_re = catalog.friendly.get(language), catalog.hostile.get(language)
    friendly = negated = 0
    for m in friendly_re.finditer(text) if friendly_re else ():
        if _NEGATION_BEFORE_RE.search(text[max(0, m.start() - 40) : m.start()]):
            negated += 1
        else:
            friendly += 1
    remainder = friendly_re.sub(" ", text) if friendly_re else text
    hostile = (len(hostile_re.findall(remainder)) if hostile_re else 0) + negated
    hits = friendly + hostile
    if hits == 0:
        return round(verb_stance, 3)
    lex = (friendly - hostile) / hits * min(1.0, 0.5 + 0.25 * hits)
    score = lex if verb_stance == 0.0 else 0.6 * verb_stance + 0.4 * lex
    return round(max(-1.0, min(1.0, score)), 3)


def classify_topic(text: str, catalog: Catalog) -> str:
    best, best_hits = "general", 0
    for topic, rx in catalog.topics.items():
        hits = len(rx.findall(text)) if rx else 0
        if hits > best_hits:
            best, best_hits = topic, hits
    return best


def classify_narrative(text: str, catalog: Catalog, verb: str = "", language: str = "en") -> str:
    """What the statement does: the speech verb decides first, then words in the text.

    "Netanyahu threatens Hamas" -> threat; "Lapid: the government must resign" -> demand."""
    v = (verb or "").lower()
    for rule in catalog.narratives:
        if v and v in rule.verbs:
            return rule.key
    text = text or ""
    for rule in catalog.narratives:
        rx = rule.words_re(language)
        for m in rx.finditer(text) if rx is not None else ():
            # "לא מתכוון להתפטר" / "will not resign" is not a demand to resign
            if not _NEGATION_BEFORE_RE.search(text[max(0, m.start() - 20) : m.start()]):
                return rule.key
    return "statement"


def split_segments(text: str) -> list[str]:
    """Sentences / headline parts, keeping "U.S. Treasury" together.

    Pieces are re-joined with their original separator, so every segment stays a
    verbatim substring of ``text``.
    """
    parts = _SEGMENT_SPLIT_RE.split(text)  # [text, sep, text, sep, ...]
    merged: list[str] = [parts[0]]
    for i in range(1, len(parts), 2):
        sep, piece = parts[i], parts[i + 1]
        if sep.isspace() and "\n" not in sep and _ABBREV_END_RE.search(merged[-1]):
            merged[-1] = f"{merged[-1]}{sep}{piece}"
        else:
            merged.append(piece)
    return [seg.strip(" \t,.") for seg in merged if len(seg.strip(" \t,.")) >= 8]


def _quoted(segment: str) -> Optional[str]:
    masked = _GERSHAYIM_RE.sub("\u0000", segment)  # same length: spans stay valid
    m = _QUOTE_RE.search(masked)
    if not m:
        return None
    grp = 1 if m.group(1) is not None else 2
    text = segment[m.start(grp) : m.end(grp)].strip(" ,;:")
    return text if len(text.split()) >= MIN_QUOTE_WORDS else None


# Between two targets of one statement: "Gantz and Lapid", "Gantz, Lapid", "גנץ ולפיד".
_LIST_GAP_RE = re.compile(r"^\s*(?:,|and|&|ו)?\s*$", re.IGNORECASE)
APPOSITIVE_MAX_GAP = 15  # "IDF chief Eyal Zamir" → Zamir


def _is_place(text: str, m: ActorMention) -> bool:
    return bool(_PLACE_BEFORE_RE.search(text[max(0, m.start - 20) : m.start]))


def _targets_after(mentions: list[ActorMention], after: int, speaker: str, catalog: Catalog, text: str) -> list[str]:
    """Who the statement is about: the first actor named after the verb, plus any actors
    listed together with it ("Gantz and Lapid"). Later names ("... strike on Iran") are context."""
    spec = catalog.actors.get(speaker)
    skip = {speaker, *(spec.affiliations if spec else ())}
    cands = []
    for m in mentions:
        if m.start < after or m.compound or m.slug in skip or _is_place(text, m):
            continue
        # Speaking about one's own country says nothing about whom ("IDF says rockets hit Israel").
        tspec_own = catalog.actors.get(m.slug)
        if spec and tspec_own and tspec_own.actor_type == "state" and tspec_own.name == spec.country:
            continue
        # A state's own leader is not a target of the state ("White House: Eisenkot to meet Trump").
        tspec = catalog.actors.get(m.slug)
        if tspec and speaker in tspec.affiliations:
            continue
        cands.append(m)
    # "IDF chief Eyal Zamir": the person, not their institution.
    cands = [
        m for i, m in enumerate(cands)
        if not (
            i + 1 < len(cands)
            and cands[i + 1].start - m.end <= APPOSITIVE_MAX_GAP
            and m.slug in catalog.actors[cands[i + 1].slug].affiliations
        )
    ]
    if not cands:
        return []
    chosen = [cands[0]]
    for m in cands[1:]:
        gap = text[chosen[-1].end : m.start]
        joined = _LIST_GAP_RE.match(gap) or (m.prefix.startswith("ו") and not gap.strip())
        if not joined:
            break
        chosen.append(m)
    return list(dict.fromkeys(m.slug for m in chosen))


def _build(catalog: Catalog, language: str, speaker: str, targets: list[str], quote: str, clause: str,
           verb: str, context: str, is_direct: bool) -> list[ExtractedStatement]:
    verb_stance = catalog.verb_stance(verb) or COLON_SUBJECT_WORDS.get(verb.lower(), 0.0)
    stance = score_stance(quote if is_direct else clause, catalog, verb_stance, language)
    topic = classify_topic(clause if not is_direct else f"{clause} {quote}", catalog)
    narrative = classify_narrative(quote if is_direct else clause, catalog, verb, language)
    conf = 0.45 + (0.15 if is_direct else 0.0) + (0.1 if catalog.actors[speaker].actor_type == "person" else 0.0)
    conf += 0.1 if targets else 0.0
    return [
        ExtractedStatement(
            speaker=speaker, target=t, quote=quote, context=context, is_direct_quote=is_direct,
            verb=verb.lower(), topic=topic, stance=stance, confidence=round(min(conf, 0.9), 2),
            narrative=narrative,
        )
        for t in (targets or [None])
    ]


def _extract_clause(catalog: Catalog, language: str, clause: str, segment: str, context: str) -> list[ExtractedStatement]:
    mentions = find_actor_mentions(clause, catalog)
    verb_re = catalog.verb_res.get(language)
    if not mentions or verb_re is None:
        return []
    for vm in verb_re.finditer(clause):
        v_start, v_end = vm.span()
        if any(m.start < v_end and v_start < m.end for m in mentions):
            continue  # inside a name: "United States" is no "states"
        if language == "en":
            verb = vm.group(1).lower()
            if verb in _PASSIVE_VERBS and _PASSIVE_AFTER_RE.match(clause[v_end:]):
                return []  # "Biden urged to review aid": someone else urged him
            if _NOT_SAID_BEFORE_RE.search(clause[max(0, v_start - 20) : v_start]):
                return []  # "Biden needs to tell", "fails to condemn ... Attacks": not his words
        # The speaker ends shortly before the verb, with no quote mark or clause boundary
        # in between ('"... Iran ...," said Netanyahu' must not credit Iran).
        before = [
            m for m in mentions
            if m.end <= v_start
            and v_start - m.end <= MAX_SPEAKER_GAP_CHARS
            and m.can_speak
            and not _is_agent(clause, m)
            and not _is_place(clause, m)
            and not _GAP_BREAK_RE.search(clause[m.end:v_start])
        ]
        speaker = before[-1].slug if before else None
        if (
            speaker is not None
            and vm.group(1).lower() in COMBAT_VERBS
            and catalog.actors[speaker].actor_type != "person"
            and _quoted(segment) is None
        ):
            continue  # a military act, not a statement
        if speaker is not None:
            targets = _targets_after(mentions, v_end, speaker, catalog, clause)
        else:
            # Inverted attribution: '"...," said Trump' / 'אמר נתניהו' — targets are named before the verb.
            # In Hebrew only a name right after the verb counts: "מגנה ... על ישראל" is the object.
            max_gap = 2 if language == "he" else 25
            after = [m for m in mentions if m.start >= v_end and m.start - v_end <= max_gap and m.can_speak]
            if not after or (language == "en" and vm.group(1).lower() not in ("said", "says", "told")):
                continue
            # '"...," says Trump' / '..., says US envoy': only after a quote or comma, never
            # "U.N. chief says Israel, Gaza fighting appalling" (Israel is what was said).
            if language == "en" and not re.search(r"[,\"'”’]\s*$", clause[:v_start]):
                continue
            # ...and the name ends the sentence ("..., says US envoy"), unlike
            # "Netanyahu defends strikes, says Israel will do whatever it takes".
            if language == "en" and len(clause[after[0].end :].split()) > 2:
                continue
            # ...right after the verb ("says US envoy"), not as an object: "Vance rules out
            # wider war, says final call rests with Trump" is Vance speaking about Trump.
            if language == "en" and _INVERTED_GAP_BREAK_RE.search(clause[v_end : after[0].start]):
                continue
            speaker = after[0].slug
            targets = _targets_after([m for m in mentions if m.end <= v_start], 0, speaker, catalog, clause)
        quoted = _quoted(segment)
        if quoted is None:
            # "Lapid responds to Gantz: ready for elections" — the words after the colon.
            clause_pos = segment.find(clause)
            colon = segment.find(": ", max(0, clause_pos + v_end))
            after_colon = segment[colon + 2 :].strip() if colon >= 0 else ""
            if len(after_colon) >= 8:
                quoted = after_colon
        quote = quoted or clause
        return _build(catalog, language, speaker, targets, quote, clause, vm.group(1), context, quoted is not None)
    return []


# Words allowed around the name in a "Name: quote" headline: titles and posts only.
# Anything else ("ממשלת איזנקוט:", "Drama at Netanyahu trial:") makes it a label, not a quote.
TITLE_WORDS = {
    "president", "pm", "prime", "minister", "defense", "defence", "foreign", "finance", "justice",
    "energy", "secretary", "state", "treasury", "leader", "opposition", "former", "ex", "israeli",
    "iranian", "us", "u.s.", "american", "russian", "saudi", "chief", "chairman", "chair", "mk",
    "spokesman", "spokeswoman", "spokesperson", "envoy", "senior", "official", "gen", "general",
    "deputy", "head", "speaker", "ceo", "the", "fm",
    "שר", "השר", "שרת", "השרה", "ראש", "הממשלה", 'רה"מ', 'רוה"מ', 'יו"ר', "נשיא", "הנשיא", 'ח"כ',
    'חה"כ', "הביטחון", "האוצר", "החוץ", "המשפטים", "האופוזיציה", "לשעבר", "מנהיג", "דובר", "דוברת",
    'הרמטכ"ל', 'רמטכ"ל', "סגן", "סגנית", "בכיר",
}
_TOKEN_RE = re.compile(r"\S+")
# "X on Y:" / "X against Y:" headlines; the value is the stance the word itself carries.
COLON_SUBJECT_WORDS = {"on": 0.0, "about": 0.0, "against": -0.5, "vs": -0.4, "על": 0.0, "נגד": -0.5}
_AGENT_BEFORE_RE = re.compile(r"(?:\bby|על ידי|ע\"י)\s*$", re.IGNORECASE)


def _norm_token(tok: str) -> str:
    tok = tok.replace("״", '"').replace("''", '"').strip(",.;:()[]–—-")
    tok = re.sub(r"['’]s$", "", tok)
    return tok.lower()


def _only_titles(text: str, start: int, end: int, mentions: list[ActorMention]) -> bool:
    for t in _TOKEN_RE.finditer(text[start:end]):
        a, b = start + t.start(), start + t.end()
        inside_other = any(m.start <= a and b <= m.end + 2 for m in mentions)  # "Iran's"
        tok = _norm_token(t.group(0))
        if tok and not inside_other and tok not in TITLE_WORDS:
            return False
    return True


def _is_agent(text: str, m: ActorMention) -> bool:
    """'shot by the IDF' / 'שנורה על ידי צה"ל': the name is the doer of a passive verb, not a speaker."""
    return bool(_AGENT_BEFORE_RE.search(text[max(0, m.start - 12) : m.start]))


def colon_speaker(who_text: str, catalog: Catalog) -> Optional[tuple[str, list[ActorMention], str]]:
    """For a 'Name: quote' headline: the speaker slug, any addressed actors and the verb to record
    ("says", or "on"/"against"/"נגד"... for "X against Y:"). None when the part before the colon
    is a label rather than a name ('ממשלת איזנקוט:', 'Drama in X trial:')."""
    mentions = find_actor_mentions(who_text, catalog)
    for m in mentions:
        if not m.can_speak or _is_agent(who_text, m) or not _only_titles(who_text, 0, m.start, mentions):
            continue
        rest = who_text[m.end :]
        first = _TOKEN_RE.search(rest)
        if not rest.strip():
            return m.slug, [], "says"
        if rest.lstrip().startswith(",") and _only_titles(who_text, m.end, len(who_text), mentions):
            return m.slug, [], "says"  # "Netanyahu, former PM:"
        # "השר גינזבורג מכחול לבן:", "ח"כ סובה מישראל ביתנו:" — the speaker's party, after מ (from).
        later = [x for x in mentions if x.start >= m.end]
        if (
            later
            and "מ" in later[0].prefix
            and catalog.actors[later[0].slug].actor_type == "org"
            and not who_text[m.end : later[0].start].strip()
            and _only_titles(who_text, later[0].end, len(who_text), mentions)
        ):
            return m.slug, [], "says"
        # Addressee or subject: "Gantz to Netanyahu:", "גנץ לנתניהו:", "איזנקוט לשגריר ארה"ב:",
        # "נתניהו על בנט:" (on), "ליברמן נגד גנץ:" (against), "Netanyahu on Bennett:"
        word = first.group(0).lower() if first else ""
        if word in COLON_SUBJECT_WORDS:
            about = [x for x in mentions if x.start >= m.end and not x.compound]
            if about and _only_titles(who_text, m.end + rest.index(first.group(0)) + len(word), about[0].start, mentions) \
                    and all(_only_titles(who_text, a.end, (about[i + 1].start if i + 1 < len(about) else len(who_text)), mentions) for i, a in enumerate(about)):
                return m.slug, about, word
        if first and (word == "to" or (word.startswith("ל") and len(word) > 2)):
            addressed = [x for x in mentions if x.start >= m.end and not x.compound]
            if addressed and all(_only_titles(who_text, a.end, (addressed[i + 1].start if i + 1 < len(addressed) else len(who_text)), mentions) for i, a in enumerate(addressed)):
                return m.slug, addressed, "says"
            if not addressed and len(rest.split()) <= 3:
                return m.slug, [], "says"  # "ליברמן לסרוגים:" (to a news site)
        # Not this name; a later one may still be the speaker ("Iran's Araghchi:").
    return None


# ── Input cleanup ───────────────────────────────────────────────────────────


def clean_text(text: Optional[str]) -> str:
    """Decode HTML entities (feeds double-encode them: "&amp;nbsp;") and collapse whitespace."""
    text = text or ""
    for _ in range(2):
        text = html.unescape(text)
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _compare_form(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def tidy_article(title: Optional[str], summary: Optional[str]) -> tuple[str, str]:
    """Clean headline and summary; drop a summary that only repeats the headline
    (Google News: "<headline>&nbsp;&nbsp;<outlet>"), so one headline is not read twice."""
    title, summary = clean_text(title), clean_text(summary)
    head = _compare_form(title)[:120]
    if summary and head and _compare_form(summary).startswith(head):
        summary = ""
    return title, summary


# Quotes that are no statement: "report", "5 outlets compared", "Iran FM Araghchi".
MIN_STATEMENT_WORDS = 2  # Hebrew packs a lot in two words: "מוכנים לבחירות"
_JUNK_QUOTE_RE = re.compile(r"^\W*(?:reports?|\d+ (?:outlets|sources) compared|watch|live|video|photos?)\W*$", re.IGNORECASE)


def is_junk_quote(quote: str, catalog: Catalog) -> bool:
    words = re.findall(r"\w+", quote)
    if len(words) < MIN_STATEMENT_WORDS or _JUNK_QUOTE_RE.match(quote):
        return True
    # Only names and titles ("Iran FM Araghchi"): nothing was said.
    rest = quote
    for m in sorted(find_actor_mentions(quote, catalog), key=lambda m: m.start, reverse=True):
        rest = rest[: m.start] + " " + rest[m.end :]
    left = [w for w in re.findall(r"\w+", rest) if _norm_token(w) not in TITLE_WORDS]
    return not left


def extract_statements(
    title: str, summary: Optional[str], catalog: Catalog, language: Optional[str] = None
) -> list[ExtractedStatement]:
    """Extract speaker→target statements from an article's headline and summary.

    Every returned ``quote`` is a verbatim substring of ``title`` or ``summary`` once
    cleaned by :func:`tidy_article` (HTML entities decoded, whitespace collapsed).
    ``language`` defaults to a guess from the text (en | he).
    """
    title, summary = tidy_article(title, summary)
    summary = summary[:1500]
    lang = language or detect_language(f"{title} {summary}")
    results: list[ExtractedStatement] = []
    seen: set[tuple] = set()

    def add(items: list[ExtractedStatement]) -> None:
        for st in items:
            key = (st.speaker, st.target, normalize_quote(st.quote))
            if key not in seen and not is_junk_quote(st.quote, catalog):
                seen.add(key)
                results.append(st)

    # "Trump: Iran will pay a heavy price" / "נתניהו: ..." → the name says the rest
    headline = split_segments(title)[0] if title and split_segments(title) else ""
    cm = _COLON_HEADLINE_RE.match(headline)
    verb_re = catalog.verb_res.get(lang)
    if cm and not (verb_re and verb_re.search(cm.group("who"))):
        found = colon_speaker(cm.group("who"), catalog)
        # "Israel: mobs spread violence", "ארה"ב: האינפלציה עלתה": a country before a colon is a
        # dateline unless what follows is a quote.
        if found and catalog.actors[found[0]].actor_type == "state" and _quoted(cm.group("what")) is None:
            found = None
        if found:
            speaker, addressed, verb = found
            who_text, what = cm.group("who"), cm.group("what").strip()
            targets = (
                _targets_after(addressed, 0, speaker, catalog, who_text)
                if addressed
                else _targets_after(find_actor_mentions(what, catalog), 0, speaker, catalog, what)
            )
            quoted = _quoted(what)
            add(_build(catalog, lang, speaker, targets, quoted or what, what, verb, title, quoted is not None))

    connector_re = catalog.connector_res.get(lang)
    for source in (title, summary):
        for segment in split_segments(source):
            clauses = connector_re.split(segment) if connector_re else [segment]
            for clause in clauses:
                clause = clause.strip(" \t,.")
                if len(clause) >= 8:
                    add(_extract_clause(catalog, lang, clause, segment, source))
    return results


def normalize_quote(quote: str) -> str:
    return re.sub(r"[^\w]+", " ", quote.lower()).strip()


def statement_dedup_key(speaker: str, target: Optional[str], quote: str, said_at: datetime) -> str:
    if said_at.tzinfo is None:
        said_at = said_at.replace(tzinfo=timezone.utc)
    day = said_at.astimezone(timezone.utc).date().isoformat()
    raw = f"{speaker}|{target or '-'}|{normalize_quote(quote)[:300]}|{day}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def statement_quote_key(speaker_id: int, target_id: Optional[int], quote: str) -> str:
    """Same speaker, target and words, any day (see ``REPEAT_WINDOW`` in the ingestor)."""
    raw = f"{speaker_id}|{target_id or '-'}|{normalize_quote(quote)[:300]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── Optional LLM pass ───────────────────────────────────────────────────────


def llm_system_prompt(catalog: Catalog) -> str:
    return (
        "You extract public statements from news. Given a headline and summary (any language), "
        "return ONLY a JSON object {\"statements\": [...]} where each item has:\n"
        "- speaker: actor slug of who made the statement (must be from the allowed list)\n"
        "- target: actor slug the statement is about, or null (allowed list only)\n"
        "- quote: an EXACT, character-for-character substring of the input text carrying the statement "
        "(keep the original language, do not translate)\n"
        "- topic: one of " + ", ".join(catalog.topic_list) + "\n"
        "- stance: float -1.0 (hostile/threatening toward target) .. +1.0 (conciliatory/supportive)\n"
        "- confidence: float 0..1\n"
        "Only include statements actually made by the speaker (not by journalists or unnamed sources). "
        "Return {\"statements\": []} if there are none."
    )


def llm_user_message(title: str, summary: Optional[str], catalog: Catalog) -> str:
    allowed = ", ".join(f"{a.slug} ({a.name})" for a in catalog.actors.values())
    title, summary = tidy_article(title, summary)
    return f"Allowed actors: {allowed}\n\nHeadline: {title}\nSummary: {summary or ''}"


def parse_llm_statements(
    raw_text: str, title: str, summary: Optional[str], catalog: Catalog
) -> Optional[list[ExtractedStatement]]:
    """Validate LLM output. Returns None when the response is unusable.

    Statements whose quote is not a verbatim substring of the source, or whose speaker/target
    is not in the catalog, are dropped: the model may only point at text, never write it.
    """
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    items = obj.get("statements") if isinstance(obj, dict) else None
    if not isinstance(items, list):
        return None

    title, summary = tidy_article(title, summary)
    source = f"{title}\n{summary or ''}"
    quoted_spans = [q for q in (_quoted(title), _quoted(summary or "")) if q]
    out: list[ExtractedStatement] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        speaker, target = it.get("speaker"), it.get("target") or None
        quote = str(it.get("quote") or "").strip()
        if speaker not in catalog.actors or (target is not None and target not in catalog.actors):
            continue
        if target == speaker or len(quote) < 8 or quote not in source:
            continue
        try:
            stance = max(-1.0, min(1.0, float(it.get("stance", 0.0))))
            confidence = max(0.0, min(1.0, float(it.get("confidence", 0.6))))
        except (TypeError, ValueError):
            continue
        topic = it.get("topic") if it.get("topic") in catalog.topic_list else classify_topic(quote, catalog)
        out.append(
            ExtractedStatement(
                speaker=speaker, target=target, quote=quote,
                context=title if quote in title else (summary or title),
                is_direct_quote=any(quote in q or q in quote for q in quoted_spans),
                verb="llm", topic=topic, stance=round(stance, 3), confidence=round(confidence, 2),
                narrative=classify_narrative(quote, catalog, language=detect_language(quote)),
            )
        )
    return out
