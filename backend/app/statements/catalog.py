"""Load topic packs (config/packs/*.toml) into a matching catalog.

A *pack* is one subject area ("oil_geopolitics", "israel_politics"): its actors with their
aliases, its topics, and optional extra speech verbs / tone words per language.
``_core.toml`` holds the language rules every pack shares.

The same actor slug in several packs is one actor: aliases, affiliations and domains are
merged; the first pack (alphabetical) wins for name, role and country.
A :class:`Catalog` is built for a set of domains, so a channel only recognises the actors
of the packs it is configured for.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

PACKS_DIR = Path(__file__).parent / "config" / "packs"
CORE_KEY = "core"

HEBREW_RE = re.compile(r"[\u0590-\u05FF]")
# One-letter Hebrew prefixes (and, the, in, as, to, from, that) can be glued to a name.
HEBREW_PREFIX = r"(?:[והבכלמש]{1,2})?"


@dataclass
class ActorSpec:
    slug: str
    name: str
    actor_type: str  # person | state | org
    aliases: tuple[str, ...]
    country: Optional[str] = None
    role: Optional[str] = None
    affiliations: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()


@dataclass
class Pack:
    key: str
    name: str
    description: str = ""
    actors: list[ActorSpec] = field(default_factory=list)
    topics: dict[str, list[str]] = field(default_factory=dict)
    verbs: dict[str, dict[str, float]] = field(default_factory=dict)  # lang -> verb -> stance
    lexicon: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # lang -> friendly/hostile
    connectors: dict[str, list[str]] = field(default_factory=dict)  # lang -> words
    narratives: dict[str, dict] = field(default_factory=dict)  # key -> {label, verbs, en, he}


@dataclass(frozen=True)
class NarrativeRule:
    """What a statement *does* (threat, accusation, demand...), recognised by its speech
    verb first and otherwise by words in the text."""

    key: str
    label: str
    verbs: frozenset[str]
    words: tuple[tuple[str, Optional[re.Pattern]], ...]  # (lang, pattern)

    def words_re(self, language: str) -> Optional[re.Pattern]:
        return dict(self.words).get(language)


class PackError(ValueError):
    pass


def _parse_pack(path: Path) -> Pack:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise PackError(f"{path.name}: {e}") from e
    key = raw.get("key") or path.stem
    actors = []
    for i, a in enumerate(raw.get("actors", [])):
        missing = [f for f in ("slug", "name", "type", "aliases") if not a.get(f)]
        if missing:
            raise PackError(f"{path.name}: actor #{i + 1} is missing {', '.join(missing)}")
        if a["type"] not in ("person", "state", "org"):
            raise PackError(f"{path.name}: actor {a['slug']} has type {a['type']!r} (person|state|org)")
        actors.append(
            ActorSpec(
                slug=a["slug"], name=a["name"], actor_type=a["type"], aliases=tuple(a["aliases"]),
                country=a.get("country"), role=a.get("role"),
                affiliations=tuple(a.get("affiliations", ())), domains=(key,),
            )
        )
    return Pack(
        key=key,
        name=raw.get("name", key),
        description=raw.get("description", ""),
        actors=actors,
        topics={t: list(ws) for t, ws in raw.get("topics", {}).items()},
        verbs={lang: {v.lower(): float(s) for v, s in vs.items()} for lang, vs in raw.get("verbs", {}).items()},
        lexicon={lang: {k: list(v) for k, v in lx.items()} for lang, lx in raw.get("lexicon", {}).items()},
        connectors={lang: list(ws) for lang, ws in raw.get("connectors", {}).items()},
        narratives={k: dict(v) for k, v in raw.get("narratives", {}).items()},
    )


@lru_cache(maxsize=1)
def load_packs(packs_dir: Path = PACKS_DIR) -> dict[str, Pack]:
    """All packs by key, core first then alphabetical."""
    packs: dict[str, Pack] = {}
    for path in sorted(packs_dir.glob("*.toml")):
        pack = _parse_pack(path)
        if pack.key in packs:
            raise PackError(f"duplicate pack key {pack.key!r} ({path.name})")
        packs[pack.key] = pack
    if CORE_KEY not in packs:
        raise PackError("config/packs/_core.toml is missing")
    return packs


def domain_packs() -> dict[str, Pack]:
    """Selectable subject packs (everything except core)."""
    return {k: p for k, p in load_packs().items() if k != CORE_KEY}


def merge_actors(packs: Iterable[Pack]) -> dict[str, ActorSpec]:
    merged: dict[str, ActorSpec] = {}
    for pack in packs:
        for a in pack.actors:
            cur = merged.get(a.slug)
            if cur is None:
                merged[a.slug] = ActorSpec(**{**a.__dict__})
                continue
            cur.aliases = tuple(dict.fromkeys(cur.aliases + a.aliases))
            cur.affiliations = tuple(dict.fromkeys(cur.affiliations + a.affiliations))
            cur.domains = tuple(dict.fromkeys(cur.domains + a.domains))
            cur.country = cur.country or a.country
            cur.role = cur.role or a.role
    return merged


def all_actors() -> dict[str, ActorSpec]:
    """Every actor across all packs, merged, for the ``actors`` table."""
    return merge_actors(domain_packs().values())


def _alias_pattern(alias: str) -> re.Pattern:
    escaped = re.escape(alias)
    if HEBREW_RE.search(alias):
        # Hebrew writes acronyms and transliterations with " or ״ and ' or ׳ (צה"ל / צה״ל).
        body = escaped.replace('"', '["״]').replace("'", "['׳’]")
        return re.compile(rf"(?<![\w])(?P<prefix>[והבכלמש]{{1,2}})?{body}(?![\w])")
    # Single-word aliases are proper nouns and match case exactly, so "us", "shell company"
    # or "fed up" never count as actors. Multi-word aliases ignore case.
    body = escaped.replace("'", "['’]")
    case_sensitive = " " not in alias or alias.replace(".", "").replace("+", "").isupper()
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<![\w.]){body}(?![\w+]|\.\w)", flags)


def _words_re(words: Iterable[str], hebrew_prefix: bool = False) -> Optional[re.Pattern]:
    words = [w for w in words if w]
    if not words:
        return None
    en = [w for w in words if not HEBREW_RE.search(w)]
    he = [w for w in words if HEBREW_RE.search(w)]
    parts = []
    if en:
        parts.append(r"\b(?:" + "|".join(en) + r")\b")
    if he:
        prefix = HEBREW_PREFIX if hebrew_prefix else ""
        parts.append(r"(?<![\w])" + prefix + r"(?:" + "|".join(he) + r")(?![\w])")
    return re.compile("|".join(parts), re.IGNORECASE)


@dataclass
class Catalog:
    """Everything the extractor needs for one set of domains."""

    domains: tuple[str, ...]
    actors: dict[str, ActorSpec]
    alias_index: list[tuple[re.Pattern, str]]
    topics: dict[str, re.Pattern]
    verbs: dict[str, dict[str, float]]
    verb_res: dict[str, re.Pattern]
    friendly: dict[str, Optional[re.Pattern]]
    hostile: dict[str, Optional[re.Pattern]]
    connector_res: dict[str, Optional[re.Pattern]]
    narratives: tuple[NarrativeRule, ...] = ()

    @property
    def topic_list(self) -> list[str]:
        return list(self.topics) + ["general"]

    def verb_stance(self, verb: str) -> float:
        v = verb.lower()
        for lang_verbs in self.verbs.values():
            if v in lang_verbs:
                return lang_verbs[v]
        return 0.0


def _verb_re(verbs: Iterable[str], lang: str) -> re.Pattern:
    alts = "|".join(sorted((re.escape(v) for v in verbs), key=len, reverse=True))
    if lang == "he":
        # Hebrew verbs take ו/ש prefixes: "ונתניהו אמר", "שתקף"
        return re.compile(rf"(?<![\w-])(?:[וש])?({alts})(?![\w-])")
    return re.compile(rf"(?<![\w-])({alts})(?![\w-])", re.IGNORECASE)


# An actor stored in the database that differs from the packs (added, approved, edited or
# removed through the API). Hashable so catalogs stay cached.
@dataclass(frozen=True)
class ExtraActor:
    slug: str
    name: str
    aliases: tuple[str, ...]
    actor_type: str = "person"
    role: Optional[str] = None
    domains: tuple[str, ...] = ()
    country: Optional[str] = None
    affiliations: tuple[str, ...] = ()
    active: bool = True


@lru_cache(maxsize=32)
def get_catalog(domains: tuple[str, ...] | None = None, extra: tuple[ExtraActor, ...] = ()) -> Catalog:
    """Catalog for ``domains`` (pack keys); None means every pack.

    ``extra``: actors from the database. They replace the pack version of the same slug
    (an edit), add new people, or remove one (``active=False``)."""
    packs = load_packs()
    chosen = list(domain_packs()) if domains is None else [d for d in domains if d in packs and d != CORE_KEY]
    unknown = [d for d in (domains or ()) if d not in packs]
    if unknown:
        raise PackError(f"unknown domain(s) {unknown}; packs are {sorted(domain_packs())}")
    use = [packs[CORE_KEY]] + [packs[d] for d in chosen]

    actors = merge_actors(use)
    for e in extra:
        actors.pop(e.slug, None)
        if e.active and e.aliases and (domains is None or set(e.domains) & set(chosen)):
            actors[e.slug] = ActorSpec(
                slug=e.slug, name=e.name, actor_type=e.actor_type, aliases=tuple(e.aliases), role=e.role,
                country=e.country, affiliations=tuple(e.affiliations), domains=tuple(e.domains),
            )
    alias_index = sorted(
        ((_alias_pattern(alias), a.slug) for a in actors.values() for alias in a.aliases),
        key=lambda pair: -len(pair[0].pattern),
    )

    topics: dict[str, list[str]] = {}
    verbs: dict[str, dict[str, float]] = {}
    lex: dict[str, dict[str, list[str]]] = {}
    connectors: dict[str, list[str]] = {}
    narr: dict[str, dict] = {}  # core's order first; packs add verbs/words or new narratives
    for p in use:
        for k, n in p.narratives.items():
            cur = narr.setdefault(k, {"label": n.get("label", k), "verbs": [], "words": {}})
            cur["verbs"].extend(v.lower() for v in n.get("verbs", []))
            for lang, ws in n.items():
                if lang not in ("label", "verbs"):
                    cur["words"].setdefault(lang, []).extend(ws)
        for t, ws in p.topics.items():
            topics.setdefault(t, []).extend(ws)
        for lang, vs in p.verbs.items():
            verbs.setdefault(lang, {}).update(vs)
        for lang, lx in p.lexicon.items():
            for kind, ws in lx.items():
                lex.setdefault(lang, {}).setdefault(kind, []).extend(ws)
        for lang, ws in p.connectors.items():
            connectors.setdefault(lang, []).extend(ws)

    langs = set(verbs) | set(lex) | set(connectors)
    return Catalog(
        domains=tuple(chosen),
        actors=actors,
        alias_index=alias_index,
        topics={t: _words_re(ws, hebrew_prefix=True) for t, ws in topics.items()},
        verbs=verbs,
        verb_res={lang: _verb_re(vs, lang) for lang, vs in verbs.items()},
        friendly={lang: _words_re(lex.get(lang, {}).get("friendly", []), hebrew_prefix=True) for lang in langs},
        hostile={lang: _words_re(lex.get(lang, {}).get("hostile", []), hebrew_prefix=True) for lang in langs},
        connector_res={
            lang: re.compile(r",?\s+(?:" + "|".join(re.escape(w) for w in ws) + r")\s+", re.IGNORECASE) if ws else None
            for lang, ws in ((lg, connectors.get(lg, [])) for lg in langs)
        },
        narratives=tuple(
            NarrativeRule(
                key=k, label=n["label"], verbs=frozenset(n["verbs"]),
                words=tuple((lang, _words_re(ws, hebrew_prefix=True)) for lang, ws in n["words"].items()),
            )
            for k, n in narr.items()
        ),
    )
