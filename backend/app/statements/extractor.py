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
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from app.statements.catalog import HEBREW_RE, Catalog

MAX_SPEAKER_GAP_CHARS = 40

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
            mentions.append(ActorMention(slug, s, e, m.group(0)))
    mentions.sort(key=lambda m: m.start)
    return mentions


def score_stance(text: str, catalog: Catalog, verb_stance: float = 0.0, language: str = "en") -> float:
    """-1 (hostile) .. +1 (conciliatory), blending the speech verb with lexicon hits."""
    friendly_re, hostile_re = catalog.friendly.get(language), catalog.hostile.get(language)
    friendly = len(friendly_re.findall(text)) if friendly_re else 0
    remainder = friendly_re.sub(" ", text) if friendly_re else text
    hostile = len(hostile_re.findall(remainder)) if hostile_re else 0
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
    return segment[m.start(grp) : m.end(grp)].strip(" ,;:")


def _targets_after(mentions: list[ActorMention], after: int, speaker: str, catalog: Catalog) -> list[str]:
    spec = catalog.actors.get(speaker)
    skip = {speaker, *(spec.affiliations if spec else ())}
    seen: list[str] = []
    for m in mentions:
        if m.start >= after and m.slug not in skip and m.slug not in seen:
            seen.append(m.slug)
    return seen


def _build(catalog: Catalog, language: str, speaker: str, targets: list[str], quote: str, clause: str,
           verb: str, context: str, is_direct: bool) -> list[ExtractedStatement]:
    verb_stance = catalog.verb_stance(verb)
    stance = score_stance(quote if is_direct else clause, catalog, verb_stance, language)
    topic = classify_topic(clause if not is_direct else f"{clause} {quote}", catalog)
    conf = 0.45 + (0.15 if is_direct else 0.0) + (0.1 if catalog.actors[speaker].actor_type == "person" else 0.0)
    conf += 0.1 if targets else 0.0
    return [
        ExtractedStatement(
            speaker=speaker, target=t, quote=quote, context=context, is_direct_quote=is_direct,
            verb=verb.lower(), topic=topic, stance=stance, confidence=round(min(conf, 0.9), 2),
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
            targets = _targets_after(mentions, v_end, speaker, catalog)
        else:
            # Inverted attribution: '"...," said Trump' / 'אמר נתניהו' — targets are named before the verb.
            after = [m for m in mentions if m.start >= v_end and m.start - v_end <= 25]
            if not after or (language == "en" and vm.group(1).lower() not in ("said", "says", "told")):
                continue
            speaker = after[0].slug
            targets = _targets_after([m for m in mentions if m.end <= v_start or m.start > after[0].end], 0, speaker, catalog)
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


def extract_statements(
    title: str, summary: Optional[str], catalog: Catalog, language: Optional[str] = None
) -> list[ExtractedStatement]:
    """Extract speaker→target statements from an article's headline and summary.

    Every returned ``quote`` is a verbatim substring of ``title`` or ``summary``.
    ``language`` defaults to a guess from the text (en | he).
    """
    title = (title or "").strip()
    summary = (summary or "").strip()[:1500]
    lang = language or detect_language(f"{title} {summary}")
    results: list[ExtractedStatement] = []
    seen: set[tuple] = set()

    def add(items: list[ExtractedStatement]) -> None:
        for st in items:
            key = (st.speaker, st.target, normalize_quote(st.quote))
            if key not in seen:
                seen.add(key)
                results.append(st)

    # "Trump: Iran will pay a heavy price" / "נתניהו: ..." → the name says the rest
    headline = split_segments(title)[0] if title and split_segments(title) else ""
    cm = _COLON_HEADLINE_RE.match(headline)
    verb_re = catalog.verb_res.get(lang)
    if cm:
        who = find_actor_mentions(cm.group("who"), catalog)
        if who and not (verb_re and verb_re.search(cm.group("who"))):
            speaker = who[-1].slug
            what = cm.group("what").strip()
            targets = _targets_after(find_actor_mentions(what, catalog), 0, speaker, catalog)
            quoted = _quoted(what)
            add(_build(catalog, lang, speaker, targets, quoted or what, what, "says", title, quoted is not None))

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
            )
        )
    return out
