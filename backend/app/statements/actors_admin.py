"""Add, edit and remove actors in the database (the API behind /api/statements/actors).

The packs (config/packs/*.toml) are the starting list: their people are copied into
``actors`` and kept in step with the file while ``origin = 'pack'``. Anything changed here
belongs to the database from then on (``origin = 'manual'``); the file no longer
overwrites it. ``reset`` hands a person back to the file.

Every change re-reads the stored headlines that mention the person's names (old and new),
so statements appear, change or disappear at once instead of only for new articles.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import delete, or_, select, update

from app.models.statements import Actor, ActorCandidate, Statement, StatementArticle, StatementChannel
from app.statements.catalog import all_actors, domain_packs

ACTOR_TYPES = ("person", "state", "org")
MIN_ALIAS_CHARS = 2
REREAD_LIMIT = 5000  # most recent matching articles re-read after a change


class ActorAdminError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:56]


def _clean_list(values: Optional[Iterable[str]]) -> list[str]:
    return list(dict.fromkeys(re.sub(r"\s+", " ", v).strip() for v in (values or ()) if v and v.strip()))


async def _check(session, *, slug: str, actor_type: str, aliases: list[str], domains: list[str],
                 affiliations: list[str]) -> None:
    if actor_type not in ACTOR_TYPES:
        raise ActorAdminError(f"actor_type must be one of {ACTOR_TYPES}")
    if not aliases:
        raise ActorAdminError("give at least one name to match (aliases)")
    short = [a for a in aliases if len(a) < MIN_ALIAS_CHARS]
    if short:
        raise ActorAdminError(f"names too short to match safely: {short}")
    packs = domain_packs()
    bad = [d for d in domains if d not in packs]
    if not domains or bad:
        raise ActorAdminError(f"domains must be from {sorted(packs)}, got {domains}")
    if affiliations:
        known = set((await session.execute(select(Actor.slug).where(Actor.slug.in_(affiliations)))).scalars())
        missing = [a for a in affiliations if a not in known]
        if missing:
            raise ActorAdminError(f"unknown affiliations (actor slugs): {missing}")
    # The same name on two actors would make every match a coin toss.
    wanted = {a.casefold(): a for a in aliases}
    rows = (
        await session.execute(select(Actor.slug, Actor.name, Actor.aliases).where(Actor.active.is_(True), Actor.slug != slug))
    ).all()
    for other_slug, other_name, other_aliases in rows:
        clash = [wanted[a.casefold()] for a in (other_aliases or ()) if a.casefold() in wanted]
        if clash:
            raise ActorAdminError(f"{clash[0]!r} already matches {other_name} ({other_slug})", status=409)


async def _articles_mentioning(session, names: Iterable[str], domains: Iterable[str]) -> list[int]:
    """Stored articles, in channels of these domains, whose text contains one of the names."""
    names = [n for n in set(names) if len(n) >= MIN_ALIAS_CHARS]
    if not names:
        return []
    channels = [
        k for k, doms in (await session.execute(select(StatementChannel.key, StatementChannel.domains))).all()
        if set(doms or ()) & set(domains)
    ]
    if not channels:
        return []
    like = []
    for n in names:
        pat = f"%{n.replace('%', '').replace('_', '')}%"
        like += [StatementArticle.title.ilike(pat), StatementArticle.summary.ilike(pat)]
    return list(
        (
            await session.execute(
                select(StatementArticle.id)
                .where(StatementArticle.channel_key.in_(channels), or_(*like))
                .order_by(StatementArticle.published_at.desc())
                .limit(REREAD_LIMIT)
            )
        ).scalars().all()
    )


async def _mark_for_reread(session, article_ids: list[int], actor_id: Optional[int] = None) -> list[int]:
    """Drop statements built from these articles (and the actor's own) so they are rebuilt."""
    conds = []
    if article_ids:
        conds.append(Statement.article_id.in_(article_ids))
    if actor_id is not None:
        conds.append(or_(Statement.speaker_id == actor_id, Statement.target_id == actor_id))
        # Articles of the actor's statements also need a fresh read once they are gone.
        article_ids = list(set(article_ids) | set(
            (await session.execute(
                select(Statement.article_id).where(
                    or_(Statement.speaker_id == actor_id, Statement.target_id == actor_id),
                    Statement.article_id.isnot(None),
                )
            )).scalars().all()
        ))
    if conds:
        await session.execute(delete(Statement).where(or_(*conds)))
    if article_ids:
        await session.execute(update(StatementArticle).where(StatementArticle.id.in_(article_ids)).values(extracted_at=None))
    return article_ids


async def create_actor(session, *, name: str, aliases: list[str], domains: list[str], slug: Optional[str] = None,
                       actor_type: str = "person", country: Optional[str] = None, role: Optional[str] = None,
                       affiliations: Optional[list[str]] = None) -> tuple[Actor, list[int]]:
    name = (name or "").strip()
    if not name:
        raise ActorAdminError("name is empty")
    aliases = _clean_list(aliases) or [name]
    affiliations = _clean_list(affiliations)
    domains = _clean_list(domains)
    slug = slugify(slug or "") or slugify(name)
    if not slug:  # a Hebrew-only name
        n = (await session.execute(select(Actor.id).order_by(Actor.id.desc()).limit(1))).scalar() or 0
        slug = f"person-{n + 1}"
    if (await session.execute(select(Actor.id).where(Actor.slug == slug))).first():
        raise ActorAdminError(f"slug {slug!r} is taken; edit that actor or choose another slug", status=409)
    await _check(session, slug=slug, actor_type=actor_type, aliases=aliases, domains=domains, affiliations=affiliations)
    actor = Actor(
        slug=slug, name=name, actor_type=actor_type, country=country, role=role, affiliations=affiliations,
        aliases=aliases, domains=domains, origin="manual", active=True, updated_at=datetime.now(timezone.utc),
    )
    session.add(actor)
    await session.flush()
    await _resolve_candidates(session, actor)
    ids = await _mark_for_reread(session, await _articles_mentioning(session, aliases, domains))
    return actor, ids


async def _resolve_candidates(session, actor: Actor) -> None:
    """A person added by hand who was waiting in "People to review" is no longer pending."""
    names = set(actor.aliases or ())
    words_last = {a.split()[-1] for a in names if len(a.split()) >= 2}
    pending = (
        await session.execute(
            select(ActorCandidate).where(ActorCandidate.status == "pending", ActorCandidate.domain.in_(actor.domains or []))
        )
    ).scalars().all()
    for c in pending:
        if c.name in names or c.surname in words_last:
            c.status, c.actor_id, c.decided_at = "approved", actor.id, datetime.now(timezone.utc)


EDITABLE = ("name", "actor_type", "country", "role", "affiliations", "aliases", "domains")


async def update_actor(session, slug: str, changes: dict) -> tuple[Actor, list[int]]:
    actor = (await session.execute(select(Actor).where(Actor.slug == slug).with_for_update())).scalar_one_or_none()
    if actor is None:
        raise ActorAdminError(f"no actor {slug!r}", status=404)
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise ActorAdminError(f"cannot change {sorted(unknown)}; editable: {EDITABLE}")
    old_names = list(actor.aliases or ())
    new = {
        "name": (changes.get("name") or actor.name).strip(),
        "actor_type": changes.get("actor_type") or actor.actor_type,
        "country": changes["country"] if "country" in changes else actor.country,
        "role": changes["role"] if "role" in changes else actor.role,
        "affiliations": _clean_list(changes["affiliations"]) if "affiliations" in changes else list(actor.affiliations or ()),
        "aliases": _clean_list(changes["aliases"]) if "aliases" in changes else list(actor.aliases or ()),
        "domains": _clean_list(changes["domains"]) if "domains" in changes else list(actor.domains or ()),
    }
    await _check(session, slug=slug, actor_type=new["actor_type"], aliases=new["aliases"], domains=new["domains"],
                 affiliations=new["affiliations"])
    for k, v in new.items():
        setattr(actor, k, v)
    actor.origin = "manual" if actor.origin == "pack" else actor.origin
    actor.active = True
    actor.updated_at = datetime.now(timezone.utc)
    ids = await _mark_for_reread(
        session, await _articles_mentioning(session, old_names + new["aliases"], new["domains"]), actor.id
    )
    return actor, ids


async def remove_actor(session, slug: str) -> tuple[Actor, list[int]]:
    """Stop matching this actor and drop their statements. The row stays (inactive) so the
    file does not bring a pack actor back; ``reset`` or an edit makes it active again."""
    actor = (await session.execute(select(Actor).where(Actor.slug == slug).with_for_update())).scalar_one_or_none()
    if actor is None:
        raise ActorAdminError(f"no actor {slug!r}", status=404)
    actor.active = False
    actor.origin = "manual" if actor.origin == "pack" else actor.origin
    actor.updated_at = datetime.now(timezone.utc)
    ids = await _mark_for_reread(session, [], actor.id)
    return actor, ids


async def reset_actor(session, slug: str) -> tuple[Actor, list[int]]:
    """Give a pack actor back to the file: undo edits and removal."""
    spec = all_actors().get(slug)
    if spec is None:
        raise ActorAdminError(f"{slug!r} is not in the packs; nothing to reset to", status=404)
    actor = (await session.execute(select(Actor).where(Actor.slug == slug).with_for_update())).scalar_one_or_none()
    if actor is None:
        raise ActorAdminError(f"no actor {slug!r}", status=404)
    old_names = list(actor.aliases or ())
    actor.name, actor.actor_type, actor.country, actor.role = spec.name, spec.actor_type, spec.country, spec.role
    actor.affiliations, actor.aliases, actor.domains = list(spec.affiliations), list(spec.aliases), list(spec.domains)
    actor.origin, actor.active, actor.updated_at = "pack", True, datetime.now(timezone.utc)
    ids = await _mark_for_reread(
        session, await _articles_mentioning(session, old_names + list(spec.aliases), spec.domains), actor.id
    )
    return actor, ids
