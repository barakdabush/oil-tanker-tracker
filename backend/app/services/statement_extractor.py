"""Rule-based "who said what about whom" extraction from news headlines and summaries.

Pure functions only (no DB, no network) so the logic is unit-testable.

Pipeline for one text:
1. Split into clauses (sentences, headline separators, "as"/"after"/"amid" connectors).
2. Find actor mentions via the alias catalog (longest match wins, so
   "Iran's foreign minister" beats "Iran").
3. Find a speech verb ("says", "warns", "threatens", ...). The speaker is the actor that
   ends closest before the verb; targets are the other actors after the verb.
   A headline of the form "Trump: Iran will pay" is read as Trump says ...
4. Quote = text inside quotation marks if present, else the clause itself. Either way it is
   a verbatim slice of the source text, never generated.
5. Score topic (keyword vote) and stance (-1 hostile .. +1 conciliatory) from the verb and
   a small lexicon. The optional LLM pass can refine these later.

The actor catalog is deliberately small and oil-relevant: public officials, governments and
institutions only. Edit ``ACTOR_CATALOG`` to add actors; the worker upserts it on start.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass(frozen=True)
class ActorSpec:
    slug: str
    name: str
    actor_type: str  # person | state | org
    aliases: tuple[str, ...]
    country: Optional[str] = None
    role: Optional[str] = None
    affiliation: Optional[str] = None  # slug of the state/org this person speaks for


def _p(slug, name, aliases, country, role, affiliation):
    return ActorSpec(slug, name, "person", tuple(aliases), country, role, affiliation)


def _s(slug, name, aliases, country=None):
    return ActorSpec(slug, name, "state", tuple(aliases), country or name)


def _o(slug, name, aliases, country=None, affiliation=None):
    return ActorSpec(slug, name, "org", tuple(aliases), country, None, affiliation)


# Roles describe the post the person is usually quoted in; check them when editing.
ACTOR_CATALOG: tuple[ActorSpec, ...] = (
    # ── States ──────────────────────────────────────────────────────────────
    _s("united-states", "United States", ["United States", "U.S.", "US", "USA", "Washington", "White House", "Pentagon", "State Department", "Trump administration"]),
    _s("iran", "Iran", ["Iran", "Tehran", "Islamic Republic"]),
    _s("russia", "Russia", ["Russia", "Moscow", "Kremlin"]),
    _s("saudi-arabia", "Saudi Arabia", ["Saudi Arabia", "Riyadh", "Saudi government"]),
    _s("china", "China", ["China", "Beijing"]),
    _s("israel", "Israel", ["Israel", "Israeli government"]),
    _s("ukraine", "Ukraine", ["Ukraine", "Kyiv", "Kiev"]),
    _s("iraq", "Iraq", ["Iraq", "Baghdad"]),
    _s("uae", "United Arab Emirates", ["United Arab Emirates", "UAE", "U.A.E.", "Abu Dhabi"]),
    _s("qatar", "Qatar", ["Qatar", "Doha"]),
    _s("kuwait", "Kuwait", ["Kuwait"]),
    _s("oman", "Oman", ["Oman", "Muscat"]),
    _s("venezuela", "Venezuela", ["Venezuela", "Caracas"]),
    _s("india", "India", ["India", "New Delhi"]),
    _s("turkey", "Turkey", ["Turkey", "Türkiye", "Turkiye", "Ankara"]),
    _s("united-kingdom", "United Kingdom", ["United Kingdom", "Britain", "UK", "U.K.", "London", "Downing Street"]),
    _s("european-union", "European Union", ["European Union", "EU", "E.U.", "Brussels", "European Commission"], country="EU"),
    _s("japan", "Japan", ["Japan", "Tokyo"]),
    _s("norway", "Norway", ["Norway", "Oslo"]),
    _s("libya", "Libya", ["Libya", "Tripoli"]),
    _s("nigeria", "Nigeria", ["Nigeria", "Abuja"]),
    _s("kazakhstan", "Kazakhstan", ["Kazakhstan", "Astana"]),
    _s("canada", "Canada", ["Canada", "Ottawa"]),
    _s("mexico", "Mexico", ["Mexico"]),
    _s("egypt", "Egypt", ["Egypt", "Cairo"]),
    _s("yemen", "Yemen", ["Yemen"]),
    # ── People (role = post they are usually quoted in) ─────────────────────
    _p("donald-trump", "Donald Trump", ["Donald Trump", "President Trump", "Trump"], "United States", "President", "united-states"),
    _p("jd-vance", "JD Vance", ["JD Vance", "J.D. Vance", "Vance"], "United States", "Vice President", "united-states"),
    _p("marco-rubio", "Marco Rubio", ["Marco Rubio", "Rubio"], "United States", "Secretary of State", "united-states"),
    _p("scott-bessent", "Scott Bessent", ["Scott Bessent", "Bessent"], "United States", "Treasury Secretary", "united-states"),
    _p("chris-wright", "Chris Wright", ["Chris Wright", "Energy Secretary Wright", "U.S. Energy Secretary", "US Energy Secretary"], "United States", "Energy Secretary", "united-states"),
    _p("pete-hegseth", "Pete Hegseth", ["Pete Hegseth", "Hegseth"], "United States", "Defense Secretary", "united-states"),
    _p("steve-witkoff", "Steve Witkoff", ["Steve Witkoff", "Witkoff"], "United States", "Special Envoy", "united-states"),
    _p("ali-khamenei", "Ali Khamenei", ["Ali Khamenei", "Khamenei", "Supreme Leader"], "Iran", "Supreme Leader", "iran"),
    _p("masoud-pezeshkian", "Masoud Pezeshkian", ["Masoud Pezeshkian", "Pezeshkian"], "Iran", "President", "iran"),
    _p("abbas-araghchi", "Abbas Araghchi", ["Abbas Araghchi", "Araghchi", "Iran's foreign minister", "Iranian foreign minister", "Iran's top diplomat"], "Iran", "Foreign Minister", "iran"),
    _p("vladimir-putin", "Vladimir Putin", ["Vladimir Putin", "Putin"], "Russia", "President", "russia"),
    _p("dmitry-peskov", "Dmitry Peskov", ["Dmitry Peskov", "Peskov", "Kremlin spokesman"], "Russia", "Kremlin spokesman", "russia"),
    _p("sergei-lavrov", "Sergei Lavrov", ["Sergei Lavrov", "Lavrov"], "Russia", "Foreign Minister", "russia"),
    _p("alexander-novak", "Alexander Novak", ["Alexander Novak", "Novak"], "Russia", "Deputy Prime Minister (energy)", "russia"),
    _p("mohammed-bin-salman", "Mohammed bin Salman", ["Mohammed bin Salman", "MBS", "Saudi Crown Prince", "Saudi crown prince"], "Saudi Arabia", "Crown Prince", "saudi-arabia"),
    _p("abdulaziz-bin-salman", "Abdulaziz bin Salman", ["Abdulaziz bin Salman", "Prince Abdulaziz", "Saudi energy minister", "Saudi Energy Minister"], "Saudi Arabia", "Energy Minister", "saudi-arabia"),
    _p("xi-jinping", "Xi Jinping", ["Xi Jinping", "Xi"], "China", "President", "china"),
    _p("benjamin-netanyahu", "Benjamin Netanyahu", ["Benjamin Netanyahu", "Netanyahu"], "Israel", "Prime Minister", "israel"),
    _p("volodymyr-zelensky", "Volodymyr Zelensky", ["Volodymyr Zelensky", "Zelensky", "Zelenskiy", "Zelenskyy"], "Ukraine", "President", "ukraine"),
    _p("narendra-modi", "Narendra Modi", ["Narendra Modi", "Modi"], "India", "Prime Minister", "india"),
    _p("recep-erdogan", "Recep Tayyip Erdogan", ["Recep Tayyip Erdogan", "Erdogan", "Erdoğan"], "Turkey", "President", "turkey"),
    _p("ursula-von-der-leyen", "Ursula von der Leyen", ["Ursula von der Leyen", "von der Leyen"], "EU", "European Commission President", "european-union"),
    _p("kaja-kallas", "Kaja Kallas", ["Kaja Kallas", "Kallas"], "EU", "EU foreign policy chief", "european-union"),
    _p("haitham-al-ghais", "Haitham Al Ghais", ["Haitham Al Ghais", "Al Ghais", "OPEC Secretary General", "OPEC secretary general"], None, "OPEC Secretary General", "opec"),
    _p("fatih-birol", "Fatih Birol", ["Fatih Birol", "Birol"], None, "IEA Executive Director", "iea"),
    _p("amin-nasser", "Amin Nasser", ["Amin Nasser", "Aramco CEO"], "Saudi Arabia", "Saudi Aramco CEO", "saudi-aramco"),
    # ── Organizations ───────────────────────────────────────────────────────
    _o("opec", "OPEC / OPEC+", ["OPEC+", "OPEC Plus", "OPEC"]),
    _o("iea", "International Energy Agency", ["International Energy Agency", "IEA"]),
    _o("eia", "U.S. Energy Information Administration", ["Energy Information Administration", "EIA"], "United States", "united-states"),
    _o("federal-reserve", "Federal Reserve", ["Federal Reserve", "the Fed", "Fed"], "United States"),
    _o("nato", "NATO", ["NATO"]),
    _o("united-nations", "United Nations", ["United Nations", "UN Security Council", "U.N.", "UN"]),
    _o("iaea", "IAEA", ["International Atomic Energy Agency", "IAEA"]),
    _o("irgc", "IRGC", ["Islamic Revolutionary Guard Corps", "Revolutionary Guards", "Revolutionary Guard", "IRGC"], "Iran", "iran"),
    _o("houthis", "Houthis", ["Houthis", "Houthi", "Ansar Allah"], "Yemen"),
    _o("hezbollah", "Hezbollah", ["Hezbollah"], "Lebanon"),
    _o("saudi-aramco", "Saudi Aramco", ["Saudi Aramco", "Aramco"], "Saudi Arabia", "saudi-arabia"),
    _o("exxonmobil", "ExxonMobil", ["ExxonMobil", "Exxon Mobil", "Exxon"], "United States"),
    _o("chevron", "Chevron", ["Chevron"], "United States"),
    _o("shell", "Shell", ["Shell plc", "Royal Dutch Shell", "Shell"], "United Kingdom"),
    _o("bp", "BP", ["BP"], "United Kingdom"),
    _o("totalenergies", "TotalEnergies", ["TotalEnergies"], "France"),
    _o("rosneft", "Rosneft", ["Rosneft"], "Russia", "russia"),
    _o("adnoc", "ADNOC", ["ADNOC"], "United Arab Emirates", "uae"),
    _o("nioc", "National Iranian Oil Company", ["National Iranian Oil Company", "NIOC"], "Iran", "iran"),
)

ACTORS_BY_SLUG: dict[str, ActorSpec] = {a.slug: a for a in ACTOR_CATALOG}


def _alias_pattern(alias: str) -> re.Pattern:
    # Single-word aliases are proper nouns and match case exactly, so the pronoun "us",
    # "shell company" or "fed up" never counts as an actor. Multi-word aliases
    # ("Saudi energy minister") ignore case.
    case_sensitive = " " not in alias or alias.replace(".", "").replace("+", "").isupper()
    body = re.escape(alias).replace("'", "['’]")
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<![\w.]){body}(?![\w+]|\.\w)", flags)


_ALIAS_INDEX: list[tuple[re.Pattern, str]] = sorted(
    ((_alias_pattern(alias), a.slug) for a in ACTOR_CATALOG for alias in a.aliases),
    key=lambda pair: -len(pair[0].pattern),
)

# Speech verbs with a base stance: <0 hostile, >0 conciliatory, 0 neutral reporting verb.
SPEECH_VERBS: dict[str, float] = {
    "says": 0.0, "said": 0.0, "say": 0.0, "tells": 0.0, "told": 0.0, "states": 0.0,
    "claims": 0.0, "claimed": 0.0, "signals": 0.0, "signaled": 0.0, "signalled": 0.0,
    "insists": 0.0, "insisted": 0.0, "announces": 0.0, "announced": 0.0, "confirms": 0.0,
    "confirmed": 0.0, "stresses": 0.0, "reiterates": 0.0, "suggests": 0.0, "suggested": 0.0,
    "predicts": 0.0, "expects": 0.0, "hints": 0.0, "hinted": 0.0, "vows": 0.0, "vowed": 0.0,
    "pledges": 0.0, "pledged": 0.0, "calls for": 0.0, "called for": 0.0, "urges": 0.0,
    "urged": 0.0, "asks": 0.0, "asked": 0.0, "responds": 0.0, "responded": 0.0,
    "denies": -0.2, "denied": -0.2, "demands": -0.4, "demanded": -0.4,
    "warns": -0.5, "warned": -0.5, "rejects": -0.5, "rejected": -0.5, "dismisses": -0.4,
    "dismissed": -0.4, "criticizes": -0.5, "criticises": -0.5, "criticized": -0.5,
    "criticised": -0.5, "blames": -0.6, "blamed": -0.6, "accuses": -0.7, "accused": -0.7,
    "slams": -0.7, "slammed": -0.7, "blasts": -0.7, "blasted": -0.7, "condemns": -0.7,
    "condemned": -0.7, "threatens": -0.8, "threatened": -0.8, "lashes out at": -0.7,
    "praises": 0.7, "praised": 0.7, "welcomes": 0.6, "welcomed": 0.6, "hails": 0.6,
    "hailed": 0.6, "thanked": 0.6, "backs": 0.4, "agrees": 0.5, "agreed": 0.5,
    "reassures": 0.4, "extends olive branch to": 0.7,
    # Plural subjects ("Houthis threaten ...", "OPEC+ ministers say ...")
    "tell": 0.0, "insist": 0.0, "vow": 0.0, "pledge": 0.0, "urge": 0.0, "deny": -0.2,
    "demand": -0.4, "warn": -0.5, "reject": -0.5, "blame": -0.6, "accuse": -0.7,
    "slam": -0.7, "condemn": -0.7, "threaten": -0.8, "praise": 0.7, "welcome": 0.6, "hail": 0.6,
}
_VERB_RE = re.compile(
    r"(?<![\w-])(" + "|".join(sorted((re.escape(v) for v in SPEECH_VERBS), key=len, reverse=True)) + r")(?![\w-])",
    re.IGNORECASE,
)

# Conciliatory phrases are matched first and blanked out, so "lift sanctions" or
# "de-escalation" do not also count as the hostile words they contain.
_FRIENDLY_TERMS = [
    r"lift(?:s|ed|ing)? (?:the )?sanctions", r"eas(?:e|es|ed|ing) (?:the )?sanctions", r"sanctions relief",
    r"de-?escalat\w*", r"no war", r"not (?:seeking|want(?:ing)?) (?:a )?war", r"ceasefire", r"truce",
    r"peace", r"deal", r"agreement", r"talks", r"negotiat\w*", r"diplomac\w*", r"dialogue",
    r"cooperat\w*", r"partner\w*", r"progress", r"constructive", r"friend\w*", r"relief",
    r"reopen\w*", r"good faith", r"productive", r"breakthrough",
]
_HOSTILE_TERMS = [
    r"threat\w*", r"war", r"strikes?", r"attack\w*", r"retaliat\w*", r"sanction\w*", r"blockade",
    r"clos(?:e|es|ed|ing|ure) (?:the |of the )?(?:strait|hormuz)", r"seiz\w*", r"bomb\w*",
    r"military action", r"punish\w*", r"destroy\w*", r"enemy", r"maximum pressure", r"tariffs?",
    r"embargo\w*", r"escalat\w*", r"hostil\w*", r"aggress\w*", r"invad\w*", r"invasion",
    r"missiles?", r"pay a heavy price", r"consequences", r"ultimatum", r"crush\w*", r"annihilat\w*",
]
_FRIENDLY_RE = re.compile(r"\b(?:" + "|".join(_FRIENDLY_TERMS) + r")\b", re.IGNORECASE)
_HOSTILE_RE = re.compile(r"\b(?:" + "|".join(_HOSTILE_TERMS) + r")\b", re.IGNORECASE)

# Topic keyword votes; ties go to the earlier topic.
TOPICS: dict[str, list[str]] = {
    "shipping": [r"hormuz", r"strait", r"red sea", r"shipping", r"tankers?", r"vessels?", r"suez", r"bab el-?mandeb", r"navigation", r"ports?"],
    "sanctions": [r"sanction\w*", r"embargo\w*", r"ofac", r"price cap", r"shadow fleet", r"dark fleet", r"blacklist\w*"],
    "military": [r"strikes?", r"attack\w*", r"missiles?", r"drones?", r"war", r"military", r"troops", r"bomb\w*", r"retaliat\w*", r"navy", r"warships?"],
    "nuclear": [r"nuclear", r"enrichment", r"uranium", r"iaea"],
    "production": [r"opec\+?", r"output", r"production", r"barrels", r"b/?pd", r"quotas?", r"supply", r"surplus", r"demand", r"oil fields?", r"refiner\w*", r"exports?"],
    "prices": [r"oil prices?", r"crude prices?", r"brent", r"wti", r"gasoline", r"prices?", r"inflation"],
    "trade": [r"tariffs?", r"trade", r"buy\w*", r"imports?", r"purchases?"],
    "diplomacy": [r"talks", r"deal", r"negotiat\w*", r"ceasefire", r"peace", r"summit", r"meeting", r"diplomac\w*", r"envoy"],
}
_TOPIC_RES = {t: re.compile(r"\b(?:" + "|".join(ws) + r")\b", re.IGNORECASE) for t, ws in TOPICS.items()}
TOPIC_LIST = list(TOPICS) + ["general"]

_QUOTE_RE = re.compile(r"[\"“”]([^\"“”]{12,400})[\"“”]|‘([^‘’]{12,400})’")
# Sentence ends, headline separators (" - Reuters", " | Bloomberg") and semicolons.
_SEGMENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“])|;\s+|\s+[-–—|]\s+|\n+")
# Clause connectors in headlines: "Oil rises as Trump threatens Iran".
_CLAUSE_SPLIT_RE = re.compile(r",?\s+(?:as|after|amid|while|but|even as|despite|before|following)\s+", re.IGNORECASE)
_COLON_HEADLINE_RE = re.compile(r"^(?P<who>[^:]{2,60}?)\s*:\s+(?P<what>.{8,})$")

MAX_SPEAKER_GAP_CHARS = 40


@dataclass
class ActorMention:
    slug: str
    start: int
    end: int
    text: str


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
    extra: dict = field(default_factory=dict)


def find_actor_mentions(text: str) -> list[ActorMention]:
    """All non-overlapping actor mentions in ``text``, longest alias first, in text order."""
    taken: list[tuple[int, int]] = []
    mentions: list[ActorMention] = []
    for pattern, slug in _ALIAS_INDEX:
        for m in pattern.finditer(text):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            mentions.append(ActorMention(slug, s, e, m.group(0)))
    mentions.sort(key=lambda m: m.start)
    return mentions


def score_stance(text: str, verb_stance: float = 0.0) -> float:
    """-1 (hostile) .. +1 (conciliatory), blending the speech verb with lexicon hits."""
    friendly = len(_FRIENDLY_RE.findall(text))
    remainder = _FRIENDLY_RE.sub(" ", text)
    hostile = len(_HOSTILE_RE.findall(remainder))
    hits = friendly + hostile
    if hits == 0:
        return round(verb_stance, 3)
    lex = (friendly - hostile) / hits * min(1.0, 0.5 + 0.25 * hits)
    score = lex if verb_stance == 0.0 else 0.6 * verb_stance + 0.4 * lex
    return round(max(-1.0, min(1.0, score)), 3)


def classify_topic(text: str) -> str:
    best, best_hits = "general", 0
    for topic, rx in _TOPIC_RES.items():
        hits = len(rx.findall(text))
        if hits > best_hits:
            best, best_hits = topic, hits
    return best


def _segments(text: str) -> list[str]:
    out = []
    for seg in _SEGMENT_SPLIT_RE.split(text):
        seg = seg.strip(" \t,.")
        if len(seg) >= 8:
            out.append(seg)
    return out


def _quoted(segment: str) -> Optional[str]:
    m = _QUOTE_RE.search(segment)
    if not m:
        return None
    return (m.group(1) or m.group(2)).strip(" ,;:")


def _targets_after(mentions: list[ActorMention], after: int, speaker: str) -> list[str]:
    spec = ACTORS_BY_SLUG.get(speaker)
    skip = {speaker, spec.affiliation if spec else None}
    seen: list[str] = []
    for m in mentions:
        if m.start >= after and m.slug not in skip and m.slug not in seen:
            seen.append(m.slug)
    return seen


def _build(speaker: str, targets: list[str], quote: str, clause: str, verb: str,
           context: str, is_direct: bool) -> list[ExtractedStatement]:
    verb_stance = SPEECH_VERBS.get(verb.lower(), 0.0)
    stance = score_stance(quote if is_direct else clause, verb_stance)
    topic = classify_topic(clause if not is_direct else f"{clause} {quote}")
    conf = 0.45 + (0.15 if is_direct else 0.0) + (0.1 if ACTORS_BY_SLUG[speaker].actor_type == "person" else 0.0)
    conf += 0.1 if targets else 0.0
    return [
        ExtractedStatement(
            speaker=speaker, target=t, quote=quote, context=context, is_direct_quote=is_direct,
            verb=verb.lower(), topic=topic, stance=stance, confidence=round(min(conf, 0.9), 2),
        )
        for t in (targets or [None])
    ]


def _extract_clause(clause: str, segment: str, context: str) -> list[ExtractedStatement]:
    mentions = find_actor_mentions(clause)
    if not mentions:
        return []
    for vm in _VERB_RE.finditer(clause):
        v_start, v_end = vm.span()
        # The speaker ends shortly before the verb, with no quote mark or clause boundary
        # in between ('"... Iran ...," said Netanyahu' must not credit Iran).
        before = [
            m for m in mentions
            if m.end <= v_start
            and v_start - m.end <= MAX_SPEAKER_GAP_CHARS
            and not re.search(r"[.!?;\"“”]", clause[m.end:v_start])
        ]
        speaker = before[-1].slug if before else None
        if speaker is not None:
            targets = _targets_after(mentions, v_end, speaker)
        elif vm.group(1).lower() in ("said", "says", "told"):
            # Inverted attribution: '"...," said Trump' — targets are named before the verb.
            after = [m for m in mentions if m.start >= v_end and m.start - v_end <= 25]
            if not after:
                continue
            speaker = after[0].slug
            targets = _targets_after([m for m in mentions if m.end <= v_start], 0, speaker)
        else:
            continue
        quoted = _quoted(segment)
        quote = quoted or clause
        return _build(speaker, targets, quote, clause, vm.group(1), context, quoted is not None)
    return []


def extract_statements(title: str, summary: Optional[str] = None) -> list[ExtractedStatement]:
    """Extract speaker→target statements from an article's headline and summary.

    Every returned ``quote`` is a verbatim substring of ``title`` or ``summary``.
    """
    results: list[ExtractedStatement] = []
    seen: set[tuple] = set()

    def add(items: list[ExtractedStatement]) -> None:
        for st in items:
            key = (st.speaker, st.target, normalize_quote(st.quote))
            if key not in seen:
                seen.add(key)
                results.append(st)

    title = (title or "").strip()
    summary = (summary or "").strip()[:1500]

    # "Trump: Iran will pay a heavy price" → Trump says ...
    headline = _SEGMENT_SPLIT_RE.split(title)[0].strip() if title else ""
    cm = _COLON_HEADLINE_RE.match(headline)
    if cm:
        who = find_actor_mentions(cm.group("who"))
        if who and not _VERB_RE.search(cm.group("who")):
            speaker = who[-1].slug
            what = cm.group("what").strip()
            targets = _targets_after(find_actor_mentions(what), 0, speaker)
            quoted = _quoted(what)
            add(_build(speaker, targets, quoted or what, what, "says", title, quoted is not None))

    for source in (title, summary):
        for segment in _segments(source):
            for clause in _CLAUSE_SPLIT_RE.split(segment):
                clause = clause.strip(" \t,.")
                if len(clause) >= 8:
                    add(_extract_clause(clause, segment, source))
    return results


def normalize_quote(quote: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", quote.lower()).strip()


def statement_dedup_key(speaker: str, target: Optional[str], quote: str, said_at: datetime) -> str:
    if said_at.tzinfo is None:
        said_at = said_at.replace(tzinfo=timezone.utc)
    day = said_at.astimezone(timezone.utc).date().isoformat()
    raw = f"{speaker}|{target or '-'}|{normalize_quote(quote)[:300]}|{day}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── Optional LLM pass ───────────────────────────────────────────────────────

LLM_SYSTEM_PROMPT = (
    "You extract public statements from oil and geopolitics news. Given a headline and summary, "
    "return ONLY a JSON object {\"statements\": [...]} where each item has:\n"
    "- speaker: actor slug of who made the statement (must be from the allowed list)\n"
    "- target: actor slug the statement is about, or null (allowed list only)\n"
    "- quote: an EXACT, character-for-character substring of the input text carrying the statement\n"
    "- topic: one of " + ", ".join(TOPIC_LIST) + "\n"
    "- stance: float -1.0 (hostile/threatening toward target) .. +1.0 (conciliatory/supportive)\n"
    "- confidence: float 0..1\n"
    "Only include statements actually made by the speaker (not by journalists or unnamed sources). "
    "Return {\"statements\": []} if there are none."
)


def llm_user_message(title: str, summary: Optional[str]) -> str:
    allowed = ", ".join(a.slug for a in ACTOR_CATALOG)
    return f"Allowed actor slugs: {allowed}\n\nHeadline: {title}\nSummary: {summary or ''}"


def parse_llm_statements(raw_text: str, title: str, summary: Optional[str]) -> Optional[list[ExtractedStatement]]:
    """Validate LLM output. Returns None when the response is unusable.

    Statements whose quote is not a verbatim substring of the source, or whose speaker/target
    is not in the catalog, are dropped: the model may only point at text, never write it.
    """
    import json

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

    source = f"{title}\n{summary or ''}"
    out: list[ExtractedStatement] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        speaker, target = it.get("speaker"), it.get("target") or None
        quote = str(it.get("quote") or "").strip()
        if speaker not in ACTORS_BY_SLUG or (target is not None and target not in ACTORS_BY_SLUG):
            continue
        if target == speaker or len(quote) < 8 or quote not in source:
            continue
        try:
            stance = max(-1.0, min(1.0, float(it.get("stance", 0.0))))
            confidence = max(0.0, min(1.0, float(it.get("confidence", 0.6))))
        except (TypeError, ValueError):
            continue
        topic = it.get("topic") if it.get("topic") in TOPIC_LIST else classify_topic(quote)
        out.append(
            ExtractedStatement(
                speaker=speaker, target=target, quote=quote,
                context=title if quote in title else (summary or title),
                is_direct_quote=bool(_QUOTE_RE.search(source)) and quote in (_quoted(source) or ""),
                verb="llm", topic=topic, stance=round(stance, 3), confidence=round(confidence, 2),
            )
        )
    return out
