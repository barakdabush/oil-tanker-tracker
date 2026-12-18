"""Background worker: fetch every configured channel, then turn its items into statements.

Each tick (every ``STATEMENTS_TICK_SECONDS``):
1. Sync config to the DB: actors from all packs, channels from channels.toml (a channel
   removed from the file is kept with ``in_config = false`` so its history stays).
2. Fetch each enabled channel whose ``interval_minutes`` has passed. Failures are stored on
   the channel (``last_status``/``last_error``) and never stop the other channels.
3. Extract pending ``statement_articles`` with the rules of the channel's packs and
   language; optionally replace them with a validated LLM pass.
4. Upsert statements by ``dedup_key``: the same quote from many outlets on the same day (or
   again within ``REPEAT_WINDOW``, by ``quote_key``) is
   one row whose ``mention_count`` grows.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.database import async_session
from app.models.statements import Actor, Statement, StatementArticle, StatementChannel
from app.services.llm_client import complete_json
from app.statements.candidates import Sighting, approved_extra, candidate_domain, record_sightings
from app.statements.catalog import all_actors, get_catalog, domain_packs
from app.statements.discovery import find_titled_names, hebrew_verbs
from app.statements.sense import score_senses, upgrade_with_model
from app.statements.channels import KINDS, ChannelConfig, RawItem, load_channels, url_hash
from app.statements.extractor import (
    ExtractedStatement,
    detect_language,
    extract_statements,
    llm_system_prompt,
    llm_user_message,
    parse_llm_statements,
    statement_dedup_key,
    statement_quote_key,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 400
MAX_BATCHES_PER_RUN = 10
TICK_SECONDS = 120
# The same words by the same speaker within this window are one statement, mentioned again
# (outlets re-run a headline for days). Further apart they are a new statement: a repeat.
REPEAT_WINDOW = timedelta(days=3)
SAME_HOST_SPACING_SECONDS = 5.0   # between two channels on one site (several Google News searches)
RATE_LIMIT_COOLDOWN_MINUTES = 30  # after a 429, unless the site's Retry-After says longer


def is_statements_llm_configured() -> bool:
    return bool(settings.STATEMENTS_LLM_ENABLED and settings.NEWS_LLM_API_KEY and settings.NEWS_LLM_API_KEY.strip())


async def sync_actors(session) -> dict[str, int]:
    """Insert new pack actors and refresh those still managed by the file; return slug → id."""
    rows = [
        {
            "slug": a.slug, "name": a.name, "actor_type": a.actor_type, "country": a.country, "role": a.role,
            "affiliations": list(a.affiliations), "aliases": list(a.aliases), "domains": list(a.domains),
            "origin": "pack",
        }
        for a in all_actors().values()
    ]
    stmt = pg_insert(Actor).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Actor.slug],
        set_={c: stmt.excluded[c] for c in ("name", "actor_type", "country", "role", "affiliations", "aliases", "domains", "origin")},
        # People added, approved or edited through the API belong to the database now.
        where=(Actor.origin == "pack"),
    )
    await session.execute(stmt)
    return {slug: aid for slug, aid in (await session.execute(select(Actor.slug, Actor.id))).all()}


async def sync_channels(session, channels: list[ChannelConfig]) -> None:
    if channels:
        rows = [
            {
                "key": c.key, "name": c.name, "kind": c.kind, "language": c.language, "domains": list(c.domains),
                "enabled": c.enabled, "settings": c.settings, "in_config": True,
            }
            for c in channels
        ]
        stmt = pg_insert(StatementChannel).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=[StatementChannel.key],
            set_={c: stmt.excluded[c] for c in ("name", "kind", "language", "domains", "enabled", "settings", "in_config")},
        )
        await session.execute(stmt)
    await session.execute(
        update(StatementChannel)
        .where(StatementChannel.key.notin_([c.key for c in channels] or [""]))
        .values(in_config=False, enabled=False)
    )


async def store_items(session, channel: ChannelConfig, items: list[RawItem]) -> int:
    """Insert fetched items as pending statement_articles; returns how many were new."""
    rows = [
        {
            "channel_key": channel.key, "url_hash": url_hash(it.url), "url": it.url,
            "source_name": (it.source_name or channel.name)[:160], "title": it.title,
            "summary": it.summary, "published_at": it.published_at,
            "language": detect_language(f"{it.title} {it.summary}", default=channel.language),
            "news_article_id": it.news_article_id,
        }
        for it in items
        if it.title and it.url
    ]
    count = 0
    for i in range(0, len(rows), 500):
        res = await session.execute(
            pg_insert(StatementArticle)
            .values(rows[i : i + 500])
            .on_conflict_do_nothing(index_elements=["channel_key", "url_hash"])
            .returning(StatementArticle.id)
        )
        count += len(res.all())
    return count


def channel_host(channel: ChannelConfig) -> str:
    """Site a channel calls, so channels on one site share spacing and rate-limit cooldowns."""
    if channel.kind == "google_news":
        return "news.google.com"
    if channel.kind == "gdelt":
        return "storage.googleapis.com"
    url = channel.settings.get("url")
    return urlparse(url).netloc.lower() if url else channel.kind


def statement_domains(channel_domains: list[str], speaker_domains: tuple, target_domains: tuple) -> list[str]:
    """The channel's domains that the speaker or target belongs to (all of them if none do)."""
    hit = [d for d in channel_domains if d in speaker_domains or d in target_domains]
    return hit or list(channel_domains)


async def merge_repeats(session, values: list[dict]) -> list[dict]:
    """Fold rows that repeat a statement made within ``REPEAT_WINDOW`` into the earlier row
    (in this batch or stored): its ``mention_count`` grows and ``said_at`` becomes the
    earliest. Returns the rows still to insert."""
    if not values:
        return values
    keep: list[dict] = []
    by_key: dict[str, list[dict]] = {}
    for v in sorted(values, key=lambda v: v["said_at"]):
        same = by_key.setdefault(v["quote_key"], [])
        near = next((k for k in same if abs(v["said_at"] - k["said_at"]) <= REPEAT_WINDOW), None)
        if near is not None:
            near["mention_count"] += v["mention_count"]
            continue
        same.append(v)
        keep.append(v)

    lo = min(v["said_at"] for v in keep) - REPEAT_WINDOW
    hi = max(v["said_at"] for v in keep) + REPEAT_WINDOW
    stored = (
        await session.execute(
            select(Statement.id, Statement.quote_key, Statement.said_at, Statement.dedup_key).where(
                Statement.quote_key.in_({v["quote_key"] for v in keep}),
                Statement.said_at >= lo,
                Statement.said_at <= hi,
            )
        )
    ).all()
    if not stored:
        return keep
    by_stored: dict[str, list] = {}
    for row in stored:
        by_stored.setdefault(row.quote_key, []).append(row)
    out = []
    for v in keep:
        row = next(
            (r for r in by_stored.get(v["quote_key"], ()) if abs(v["said_at"] - r.said_at) <= REPEAT_WINDOW),
            None,
        )
        if row is None or row.dedup_key == v["dedup_key"]:
            out.append(v)  # new, or the same day's row: the upsert adds the mentions
            continue
        await session.execute(
            update(Statement)
            .where(Statement.id == row.id)
            .values(
                mention_count=Statement.mention_count + v["mention_count"],
                said_at=func.least(Statement.said_at, v["said_at"]),
            )
        )
    return out


class StatementIngestor:
    def __init__(self):
        self._llm_articles_today = 0
        self._llm_day = None
        self._host_cooldown: dict[str, datetime] = {}  # host -> do not call before
        self._host_failures: dict[str, int] = {}  # host -> consecutive 429 count
        self._sense_pending = True  # check at start for statements the model has not scored

    async def run_periodic(self):
        await asyncio.sleep(70)
        if not settings.STATEMENTS_ENABLED:
            logger.info("StatementIngestor disabled (STATEMENTS_ENABLED=false).")
            return
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"StatementIngestor run failed (non-fatal): {type(e).__name__}: {e}")
            await asyncio.sleep(TICK_SECONDS)

    # ── Fetch ────────────────────────────────────────────────────────────────

    async def fetch_channel(self, client: httpx.AsyncClient, channel: ChannelConfig) -> dict:
        now = datetime.now(timezone.utc)
        status, error, count = "ok", None, 0
        retry_after: Optional[float] = None
        async with async_session() as session:
            try:
                items = await KINDS[channel.kind].fetch(channel, client, session)
                count = await store_items(session, channel, items)
            except Exception as e:
                await session.rollback()
                status, error = "error", f"{type(e).__name__}: {e}"[:500]
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                    status = "rate_limited"
                    try:
                        retry_after = float(e.response.headers.get("Retry-After", ""))
                    except ValueError:
                        retry_after = None
                    retry_after = max(retry_after or 0.0, RATE_LIMIT_COOLDOWN_MINUTES * 60.0)
                logger.warning(f"Statements channel {channel.key} fetch failed: {error}")
            await session.execute(
                update(StatementChannel)
                .where(StatementChannel.key == channel.key)
                .values(
                    last_fetched_at=now, last_status=status, last_error=error, last_item_count=count,
                    items_total=StatementChannel.items_total + count, updated_at=now,
                )
            )
            await session.commit()
        return {"channel": channel.key, "status": status, "new_items": count, "error": error, "retry_after": retry_after}

    async def fetch_due_channels(self, client: httpx.AsyncClient, channels: list[ChannelConfig], force: bool = False) -> list[dict]:
        now = datetime.now(timezone.utc)
        async with async_session() as session:
            last = dict((await session.execute(select(StatementChannel.key, StatementChannel.last_fetched_at))).all())
        due = [
            c for c in channels
            if c.enabled and (force or last.get(c.key) is None or now - last[c.key] >= timedelta(minutes=c.interval_minutes))
        ]
        results = []
        last_call: dict[str, float] = {}
        for c in due:
            host = channel_host(c)
            until = self._host_cooldown.get(host)
            if until and datetime.now(timezone.utc) < until:
                continue  # rate-limited: leave it due, try after the cooldown
            if host in last_call:
                wait = SAME_HOST_SPACING_SECONDS - (asyncio.get_running_loop().time() - last_call[host])
                if wait > 0:
                    await asyncio.sleep(wait)
            res = await self.fetch_channel(client, c)
            last_call[host] = asyncio.get_running_loop().time()
            if res["retry_after"]:
                self._host_failures[host] = self._host_failures.get(host, 0) + 1
                backoff = res["retry_after"] * (2 ** (self._host_failures[host] - 1))
                backoff = min(backoff, 4 * 60 * 60)  # cap at 4 hours
                self._host_cooldown[host] = datetime.now(timezone.utc) + timedelta(seconds=backoff)
                logger.warning(f"Statements: {host} rate-limited us; pausing it for {backoff / 60:.0f} min.")
            else:
                self._host_failures[host] = 0
            results.append(res)
        return results

    # ── Extract ──────────────────────────────────────────────────────────────

    def _llm_budget_left(self) -> int:
        today = datetime.now(timezone.utc).date()
        if self._llm_day != today:
            self._llm_day, self._llm_articles_today = today, 0
        return max(0, settings.STATEMENTS_LLM_MAX_ARTICLES_PER_DAY - self._llm_articles_today)

    async def _llm_extract(self, client: httpx.AsyncClient, art: StatementArticle, catalog) -> Optional[list[ExtractedStatement]]:
        raw = await complete_json(client, llm_system_prompt(catalog), llm_user_message(art.title, art.summary, catalog))
        self._llm_articles_today += 1
        parsed = parse_llm_statements(raw, art.title, art.summary, catalog)
        for st in parsed or []:
            st.extra["method"] = "llm"
        return parsed

    async def _extract_batch(self, llm_client: Optional[httpx.AsyncClient], article_ids: Optional[list[int]] = None) -> dict:
        """Extract pending articles (or exactly ``article_ids``, e.g. after a person is approved)."""
        now = datetime.now(timezone.utc)
        stats = {"articles": 0, "statements": 0, "llm_articles": 0}
        packs = domain_packs()
        async with async_session() as session:
            actor_ids = await sync_actors(session)
            channel_domains = {
                k: [d for d in (doms or []) if d in packs]
                for k, doms in (await session.execute(select(StatementChannel.key, StatementChannel.domains))).all()
            }
            which = (
                StatementArticle.id.in_(article_ids) if article_ids is not None
                else StatementArticle.extracted_at.is_(None)
            )
            articles = list(
                (
                    await session.execute(
                        select(StatementArticle)
                        .where(which)
                        .order_by(StatementArticle.published_at.desc())
                        .limit(BATCH_SIZE)
                    )
                ).scalars().all()
            )
            extra = await approved_extra(session)
            sightings: list[Sighting] = []
            if not articles:
                await session.commit()
                return stats

            rows: dict[str, dict] = {}
            for art in articles:
                domains = channel_domains.get(art.channel_key) or []
                if not domains:
                    continue  # its packs were removed: nothing to match against
                catalog = get_catalog(tuple(domains), extra)
                found = extract_statements(art.title, art.summary, catalog, language=art.language)
                if art.language == "he":
                    # Unknown politicians named by title become pending candidates (never statements).
                    verbs = hebrew_verbs(catalog)
                    for text in (art.title, art.summary):
                        for name in find_titled_names(text or "", catalog, verbs):
                            sightings.append(Sighting(candidate_domain(domains), name, art.id, art.published_at))
                if found and llm_client is not None and self._llm_budget_left() > 0:
                    try:
                        llm_found = await self._llm_extract(llm_client, art, catalog)
                        if llm_found is not None:
                            found = llm_found
                            stats["llm_articles"] += 1
                    except Exception as e:
                        logger.warning(f"StatementIngestor LLM call failed, using rules: {type(e).__name__}: {e}")
                        llm_client = None  # stop calling for this batch on quota/auth/network errors

                for st in found:
                    speaker_id = actor_ids.get(st.speaker)
                    if speaker_id is None:
                        continue
                    target_id = actor_ids.get(st.target) if st.target else None
                    key = statement_dedup_key(st.speaker, st.target, st.quote, art.published_at)
                    if key in rows:
                        rows[key]["mention_count"] += 1
                        continue
                    sp, tg = catalog.actors[st.speaker], catalog.actors.get(st.target) if st.target else None
                    rows[key] = {
                        "dedup_key": key, "speaker_id": speaker_id, "target_id": target_id,
                        "said_at": art.published_at, "quote": st.quote[:2000], "context": (st.context or "")[:4000],
                        "language": art.language, "is_direct_quote": st.is_direct_quote, "verb": st.verb[:32],
                        "topic": st.topic[:32], "stance": st.stance, "confidence": st.confidence,
                        "narrative": st.narrative[:24],
                        "extraction_method": st.extra.get("method", "rule"),
                        "domains": statement_domains(domains, sp.domains, tg.domains if tg else ()),
                        "channel_key": art.channel_key, "source_name": (art.source_name or "")[:160],
                        "source_url": art.url, "article_id": art.id, "mention_count": 1,
                    }

            for v in rows.values():
                v["quote_key"] = statement_quote_key(v["speaker_id"], v["target_id"], v["quote"])
            values = await merge_repeats(session, list(rows.values()))
            # Word-list sentiment now; the model upgrades it at the end of the cycle.
            senses = score_senses([(v["quote"], v["language"], v["stance"]) for v in values])
            for v, s in zip(values, senses):
                v.update(sentiment=s.sentiment, sentiment_label=s.label, sense_method=s.method)
            for i in range(0, len(values), 500):
                stmt = pg_insert(Statement).values(values[i : i + 500])
                stmt = stmt.on_conflict_do_update(
                    index_elements=[Statement.dedup_key],
                    set_={"mention_count": Statement.mention_count + stmt.excluded.mention_count},
                )
                await session.execute(stmt)

            await record_sightings(session, sightings)
            await session.execute(
                update(StatementArticle)
                .where(StatementArticle.id.in_([a.id for a in articles]))
                .values(extracted_at=now)
            )
            await session.commit()
            stats["articles"] = len(articles)
            stats["statements"] = len(values)
        return stats

    async def run_once(self, max_batches: int = MAX_BATCHES_PER_RUN, force_fetch: bool = False) -> dict:
        channels = load_channels()
        async with async_session() as session:
            await sync_actors(session)
            await sync_channels(session, channels)
            await session.commit()

        totals = {"articles": 0, "statements": 0, "llm_articles": 0}
        async with httpx.AsyncClient(timeout=25.0) as client:
            fetched = await self.fetch_due_channels(client, channels, force=force_fetch)
            llm = client if is_statements_llm_configured() else None
            for _ in range(max_batches):
                stats = await self._extract_batch(llm)
                for k in totals:
                    totals[k] += stats[k]
                if stats["articles"] < BATCH_SIZE:
                    break
        if self._sense_pending or totals["statements"]:
            try:
                self._sense_pending = (await upgrade_with_model())["pending"]
            except Exception as e:
                logger.warning(f"Sentiment model pass failed (non-fatal): {type(e).__name__}: {e}")
        if totals["articles"] or fetched:
            logger.info(
                f"StatementIngestor: fetched {len(fetched)} channel(s), read {totals['articles']} item(s), "
                f"stored {totals['statements']} statement(s) ({totals['llm_articles']} via LLM)."
            )
        return {**totals, "channels": fetched}


async def statement_counts(session) -> dict:
    """Small health summary used by the API."""
    total = (await session.execute(select(func.count()).select_from(Statement))).scalar() or 0
    pending = (
        await session.execute(
            select(func.count()).select_from(StatementArticle).where(StatementArticle.extracted_at.is_(None))
        )
    ).scalar() or 0
    return {"total": total, "pending_articles": pending}
