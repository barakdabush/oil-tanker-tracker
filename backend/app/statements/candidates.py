"""Pending people: Hebrew politicians found by title, waiting for a person to approve them.

Flow:
1. While extracting, every Hebrew headline is scanned for "ח"כ X" / "השר X" (discovery.py).
   Names that are not known actors are recorded here per (domain, surname), with the
   articles they appeared in. Nothing else happens: they are not used in statements.
2. In the Statements tab a person approves a candidate (fixing the name if needed) or
   declines it. Declined names are kept so they are never proposed again.
3. On approval the person becomes an ``actors`` row (origin ``approved``) and the articles
   that named them are read again, so their statements appear at once.

An approved person is matched by full name or with a title ("ח"כ סופר", "השר סופר"), not by
the bare surname unless asked: many surnames are ordinary words (סופר, גולן, ארבל).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.statements import Actor, ActorCandidate, ActorCandidateMention, Statement, StatementArticle
from app.statements.catalog import ExtraActor
from app.statements.discovery import TitledName

TITLE_ROLE = {
    'ח"כ': "Knesset member", 'חה"כ': "Knesset member", "חבר הכנסת": "Knesset member",
    "חברת הכנסת": "Knesset member", "השר": "Minister", "השרה": "Minister", "שר": "Minister",
    "שרת": "Minister", "סגן השר": "Deputy minister", "סגנית השר": "Deputy minister",
    "סגן שר": "Deputy minister", "סגנית שר": "Deputy minister",
}
TITLED_ALIAS_FORMS = ('ח"כ', "השר", "השרה", "חבר הכנסת", "חברת הכנסת")


class CandidateError(ValueError):
    pass


@dataclass
class Sighting:
    domain: str
    found: TitledName
    article_id: int
    seen_at: datetime


def surname_of(name: str) -> str:
    return name.split()[-1]


def candidate_domain(domains: list[str]) -> str:
    return "israel_politics" if "israel_politics" in domains else domains[0]


async def approved_extra(session) -> tuple[ExtraActor, ...]:
    """Actors whose database row overrides the packs: added, approved, edited or removed
    through the API (origin other than ``pack``, or inactive). For ``get_catalog(..., extra=)``."""
    rows = (
        await session.execute(select(Actor).where((Actor.origin != "pack") | Actor.active.is_(False)))
    ).scalars().all()
    return tuple(
        sorted(
            (
                ExtraActor(
                    slug=a.slug, name=a.name, aliases=tuple(a.aliases or ()), actor_type=a.actor_type,
                    role=a.role, domains=tuple(a.domains or ()), country=a.country,
                    affiliations=tuple(a.affiliations or ()), active=bool(a.active),
                )
                for a in rows
            ),
            key=lambda e: e.slug,
        )
    )


async def record_sightings(session, sightings: list[Sighting]) -> int:
    """Store names found by title. Re-reading an article never counts it twice."""
    if not sightings:
        return 0
    keys = {(s.domain, surname_of(s.found.name)) for s in sightings}
    await session.execute(
        pg_insert(ActorCandidate)
        .values([{"domain": d, "surname": sn, "name": sn, "sightings": 0} for d, sn in keys])
        .on_conflict_do_nothing(index_elements=["domain", "surname"])
    )
    rows = (
        await session.execute(
            select(ActorCandidate)
            .where(tuple_(ActorCandidate.domain, ActorCandidate.surname).in_(list(keys)))
            .with_for_update()
        )
    ).scalars().all()
    by_key = {(c.domain, c.surname): c for c in rows}

    pairs = {(by_key[(s.domain, surname_of(s.found.name))].id, s.article_id) for s in sightings}
    res = await session.execute(
        pg_insert(ActorCandidateMention)
        .values([{"candidate_id": c, "article_id": a} for c, a in pairs])
        .on_conflict_do_nothing()
        .returning(ActorCandidateMention.candidate_id, ActorCandidateMention.article_id)
    )
    new_pairs = set(res.all())

    grouped: dict[int, list[Sighting]] = defaultdict(list)
    for s in sightings:
        cid = by_key[(s.domain, surname_of(s.found.name))].id
        if (cid, s.article_id) in new_pairs:
            grouped[cid].append(s)
    for cand in rows:
        new = grouped.get(cand.id)
        if not new:
            continue
        variants = Counter(cand.name_variants or {})
        titles = Counter(cand.titles or {})
        for s in new:
            variants[s.found.name] += 1
            titles[s.found.title] += 1
        times = [s.seen_at for s in new]
        cand.name_variants = dict(variants)
        cand.titles = dict(titles)
        cand.sightings = (cand.sightings or 0) + len({s.article_id for s in new})
        # The fullest form seen ("עמיחי שיקלי" over "שיקלי"), then the most frequent.
        cand.name = max(variants, key=lambda v: (len(v.split()), variants[v]))
        cand.first_seen_at = min([t for t in [cand.first_seen_at, *times] if t])
        cand.last_seen_at = max([t for t in [cand.last_seen_at, *times] if t])
    return len(new_pairs)


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:56]


def approved_aliases(name: str, match_surname: bool = False, name_en: Optional[str] = None,
                     extra: tuple[str, ...] = (), taken_surnames: frozenset[str] = frozenset()) -> list[str]:
    """Full name, plus "ח"כ <surname>" / "השר <surname>" unless another known person has that
    surname (then "השר גולן" could be either, so only the full name matches)."""
    surname = surname_of(name)
    aliases = [name] if len(name.split()) >= 2 else []
    if surname not in taken_surnames:
        aliases += [f"{t} {surname}" for t in TITLED_ALIAS_FORMS]
    if match_surname:
        aliases.append(surname)
    if name_en:
        aliases.append(name_en.strip())
    aliases += [a.strip() for a in extra if a and a.strip()]
    return list(dict.fromkeys(aliases))


async def _taken_surnames(session) -> frozenset[str]:
    rows = (await session.execute(select(Actor.aliases).where(Actor.actor_type == "person"))).scalars().all()
    return frozenset(
        alias.split()[-1] for aliases in rows for alias in (aliases or ())
        if len(alias.split()) >= 2 and re.search(r"[\u05d0-\u05ea]", alias)
    )


async def approve(
    session, candidate_id: int, name: Optional[str] = None, name_en: Optional[str] = None,
    match_surname: bool = False, aliases: tuple[str, ...] = (), role: Optional[str] = None,
) -> tuple[Actor, list[int]]:
    """Make the candidate an actor. Returns it and the articles to read again."""
    cand = await session.get(ActorCandidate, candidate_id, with_for_update=True)
    if cand is None:
        raise CandidateError("no such candidate")
    if cand.status == "approved":
        raise CandidateError("already approved")
    name = re.sub(r"\s+", " ", (name or cand.name)).strip()
    if not name:
        raise CandidateError("name is empty")
    base = _slugify(name_en or "") or f"he-person-{cand.id}"
    slug, n = base, 2
    while (await session.execute(select(Actor.id).where(Actor.slug == slug))).first():
        slug, n = f"{base}-{n}", n + 1
    top_title = Counter(cand.titles or {}).most_common(1)
    actor = Actor(
        slug=slug,
        name=name_en.strip() if name_en and name_en.strip() else name,
        actor_type="person",
        country="Israel",
        role=role or (TITLE_ROLE.get(top_title[0][0]) if top_title else None),
        affiliations=[],
        aliases=approved_aliases(name, match_surname, name_en, aliases, await _taken_surnames(session)),
        domains=[cand.domain],
        origin="approved",
    )
    if not [a for a in actor.aliases if a != (name_en or "").strip()] and not match_surname:
        raise CandidateError(
            f"another known person is also called {surname_of(name)}: give the full Hebrew name (first name and surname)"
        )
    session.add(actor)
    await session.flush()
    cand.status, cand.actor_id, cand.decided_at = "approved", actor.id, datetime.now(timezone.utc)
    cand.name = name

    article_ids = list(
        (await session.execute(
            select(ActorCandidateMention.article_id).where(ActorCandidateMention.candidate_id == cand.id)
        )).scalars().all()
    )
    if article_ids:
        # Their statements are rebuilt with the new person in them.
        await session.execute(delete(Statement).where(Statement.article_id.in_(article_ids)))
        await session.execute(
            update(StatementArticle).where(StatementArticle.id.in_(article_ids)).values(extracted_at=None)
        )
    return actor, article_ids


async def decline(session, candidate_id: int) -> ActorCandidate:
    cand = await session.get(ActorCandidate, candidate_id, with_for_update=True)
    if cand is None:
        raise CandidateError("no such candidate")
    if cand.status == "approved":
        raise CandidateError("already approved; remove the person instead")
    cand.status, cand.decided_at = "declined", datetime.now(timezone.utc)
    return cand


async def reopen(session, candidate_id: int) -> ActorCandidate:
    """Put a declined candidate back to pending (undo a decline)."""
    cand = await session.get(ActorCandidate, candidate_id, with_for_update=True)
    if cand is None:
        raise CandidateError("no such candidate")
    if cand.status != "declined":
        raise CandidateError("only a declined candidate can be reopened")
    cand.status, cand.decided_at = "pending", None
    return cand
