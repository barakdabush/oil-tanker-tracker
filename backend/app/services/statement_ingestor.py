"""Background worker that turns ingested news articles into who-said-what statements.

Every ``STATEMENTS_INTERVAL_MINUTES`` it:
1. Upserts the actor catalog (``ACTOR_CATALOG``) into ``actors``.
2. Reads articles not yet processed (``news_articles.statements_extracted_at IS NULL``),
   newest first, so the archive backfills a few batches per run.
3. Extracts statements with the zero-cost rules; when ``STATEMENTS_LLM_ENABLED`` and an LLM
   key are set, articles where the rules found something get a validated LLM pass instead.
4. Upserts statements by ``dedup_key``: the same quote syndicated by many outlets on the
   same day becomes one row whose ``mention_count`` grows.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.database import async_session
from app.models.news import NewsArticle
from app.models.statements import Actor, Statement
from app.services.llm_client import complete_json
from app.services.statement_extractor import (
    ACTOR_CATALOG,
    LLM_SYSTEM_PROMPT,
    ExtractedStatement,
    extract_statements,
    llm_user_message,
    parse_llm_statements,
    statement_dedup_key,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 400
MAX_BATCHES_PER_RUN = 10


def is_statements_llm_configured() -> bool:
    return bool(settings.STATEMENTS_LLM_ENABLED and settings.NEWS_LLM_API_KEY and settings.NEWS_LLM_API_KEY.strip())


async def ensure_actor_catalog(session) -> dict[str, int]:
    """Upsert ``ACTOR_CATALOG`` and return slug → id."""
    rows = [
        {
            "slug": a.slug, "name": a.name, "actor_type": a.actor_type, "country": a.country,
            "role": a.role, "affiliation": a.affiliation, "aliases": list(a.aliases),
        }
        for a in ACTOR_CATALOG
    ]
    stmt = pg_insert(Actor).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Actor.slug],
        set_={
            "name": stmt.excluded.name, "actor_type": stmt.excluded.actor_type,
            "country": stmt.excluded.country, "role": stmt.excluded.role,
            "affiliation": stmt.excluded.affiliation, "aliases": stmt.excluded.aliases,
        },
    )
    await session.execute(stmt)
    result = await session.execute(select(Actor.slug, Actor.id))
    return {slug: aid for slug, aid in result.all()}


class StatementIngestor:
    def __init__(self):
        self._llm_articles_today = 0
        self._llm_day = None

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
            await asyncio.sleep(max(1, settings.STATEMENTS_INTERVAL_MINUTES) * 60)

    def _llm_budget_left(self) -> int:
        today = datetime.now(timezone.utc).date()
        if self._llm_day != today:
            self._llm_day, self._llm_articles_today = today, 0
        return max(0, settings.STATEMENTS_LLM_MAX_ARTICLES_PER_DAY - self._llm_articles_today)

    async def _llm_extract(self, client: httpx.AsyncClient, art: NewsArticle) -> list[ExtractedStatement] | None:
        raw = await complete_json(client, LLM_SYSTEM_PROMPT, llm_user_message(art.title, art.summary))
        self._llm_articles_today += 1
        parsed = parse_llm_statements(raw, art.title, art.summary)
        for st in parsed or []:
            st.extra["method"] = "llm"
        return parsed

    async def run_once(self, max_batches: int = MAX_BATCHES_PER_RUN) -> dict:
        totals = {"articles": 0, "statements": 0, "llm_articles": 0}
        use_llm = is_statements_llm_configured()
        async with httpx.AsyncClient(timeout=25.0) as client:
            for _ in range(max_batches):
                stats = await self._process_batch(client if use_llm else None)
                for k in totals:
                    totals[k] += stats[k]
                if stats["articles"] < BATCH_SIZE:
                    break
        if totals["articles"]:
            logger.info(
                f"StatementIngestor: read {totals['articles']} article(s), "
                f"stored {totals['statements']} statement(s) ({totals['llm_articles']} via LLM)."
            )
        return totals

    async def _process_batch(self, llm_client: httpx.AsyncClient | None) -> dict:
        now = datetime.now(timezone.utc)
        stats = {"articles": 0, "statements": 0, "llm_articles": 0}
        async with async_session() as session:
            actor_ids = await ensure_actor_catalog(session)
            articles = list(
                (
                    await session.execute(
                        select(NewsArticle)
                        .where(NewsArticle.statements_extracted_at.is_(None))
                        .order_by(NewsArticle.published_at.desc())
                        .limit(BATCH_SIZE)
                    )
                ).scalars().all()
            )
            if not articles:
                await session.commit()
                return stats

            rows: dict[str, dict] = {}
            for art in articles:
                found = extract_statements(art.title, art.summary)
                if found and llm_client is not None and self._llm_budget_left() > 0:
                    try:
                        llm_found = await self._llm_extract(llm_client, art)
                        if llm_found is not None:
                            found = llm_found
                            stats["llm_articles"] += 1
                    except Exception as e:
                        logger.warning(f"StatementIngestor LLM call failed, using rules: {type(e).__name__}: {e}")
                        llm_client = None  # stop calling for this batch on quota/auth/network errors

                said_at = art.published_at or now
                for st in found:
                    speaker_id = actor_ids.get(st.speaker)
                    target_id = actor_ids.get(st.target) if st.target else None
                    if speaker_id is None:
                        continue
                    key = statement_dedup_key(st.speaker, st.target, st.quote, said_at)
                    if key in rows:
                        rows[key]["mention_count"] += 1
                        continue
                    rows[key] = {
                        "dedup_key": key, "speaker_id": speaker_id, "target_id": target_id,
                        "said_at": said_at, "quote": st.quote[:2000], "context": (st.context or "")[:4000],
                        "is_direct_quote": st.is_direct_quote, "verb": st.verb[:32], "topic": st.topic,
                        "stance": st.stance, "confidence": st.confidence,
                        "extraction_method": st.extra.get("method", "rule"),
                        "source_name": (art.source or "")[:128], "source_url": art.url,
                        "article_id": art.id, "mention_count": 1,
                    }

            values = list(rows.values())
            for i in range(0, len(values), 500):
                chunk = values[i : i + 500]
                stmt = pg_insert(Statement).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[Statement.dedup_key],
                    set_={"mention_count": Statement.mention_count + stmt.excluded.mention_count},
                )
                await session.execute(stmt)

            await session.execute(
                update(NewsArticle)
                .where(NewsArticle.id.in_([a.id for a in articles]))
                .values(statements_extracted_at=now)
            )
            await session.commit()
            stats["articles"] = len(articles)
            stats["statements"] = len(values)
        return stats


async def statement_counts(session) -> dict:
    """Small health summary used by the API."""
    total = (await session.execute(select(func.count()).select_from(Statement))).scalar() or 0
    pending = (
        await session.execute(
            select(func.count()).select_from(NewsArticle).where(NewsArticle.statements_extracted_at.is_(None))
        )
    ).scalar() or 0
    last_24h = (
        await session.execute(
            select(func.count())
            .select_from(Statement)
            .where(Statement.said_at >= datetime.now(timezone.utc) - timedelta(hours=24))
        )
    ).scalar() or 0
    return {"total": total, "pending_articles": pending, "last_24h": last_24h}
