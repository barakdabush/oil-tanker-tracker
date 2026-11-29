"""Dense semantic embedding service for news deduplication & historical analog matching.

Design guarantees:
- Zero heavy ML dependencies: uses plain ``httpx`` against OpenAI-compatible ``/embeddings``
  or Google Gemini ``:batchEmbedContents`` REST APIs.
- Clean no-op when unconfigured: if neither ``NEWS_EMBEDDING_ENABLED`` nor ``NEWS_LLM_ENABLED``
  is True, or no API key is configured, all calls return ``None`` / ``0`` with zero errors and
  the pipeline gracefully uses improved lexical/TF-IDF matching.
- Compact L2-normalized vectors (default 512 dims, rounded to 5 decimals) stored in
  ``NewsEvent.embedding`` JSONB for fast in-memory cosine similarity.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Iterable, Optional

import httpx
from sqlalchemy import func, or_, select

from app.config import settings
from app.database import async_session
from app.models.news import NewsEvent
from app.services.news_clusterer import EVENT_CATEGORIES, clean_news_text

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
DEFAULT_BATCH_SIZE = 40
MAX_EVENTS_PER_RUN = 200


def _effective_api_key() -> str:
    return (settings.NEWS_EMBEDDING_API_KEY or settings.NEWS_LLM_API_KEY or "").strip()


def _effective_provider() -> str:
    return (settings.NEWS_EMBEDDING_PROVIDER or settings.NEWS_LLM_PROVIDER or "openai").lower().strip()


def is_embedding_configured() -> bool:
    """Return True when embeddings are enabled (explicitly or via NEWS_LLM_ENABLED) and an API key exists."""
    enabled = bool(settings.NEWS_EMBEDDING_ENABLED or settings.NEWS_LLM_ENABLED)
    return enabled and bool(_effective_api_key())


def build_embedding_text(
    headline: str,
    summary: Optional[str] = None,
    event_type: str = "",
    chokepoints: Optional[Iterable[str]] = None,
    entities: Optional[Iterable[str]] = None,
) -> str:
    """Construct a clean, structured text representation optimized for dense semantic embeddings."""
    clean_h = clean_news_text(headline or "")
    clean_s = clean_news_text(summary or "")
    # Avoid duplicating summary when RSS feeds echo the headline verbatim
    if clean_s and clean_h and clean_s.lower().startswith(clean_h.lower()[:40]):
        clean_s = ""

    spec = EVENT_CATEGORIES.get(event_type)
    cat_label = spec.label if spec else (event_type.replace("_", " ").title() if event_type else "Oil News")

    parts = [cat_label]
    cps = [c for c in (chokepoints or ()) if c]
    if cps:
        parts.append("Chokepoints: " + ", ".join(cps))
    ents = [e for e in (entities or ()) if e]
    if ents:
        parts.append("Entities: " + ", ".join(ents[:6]))

    prefix = " | ".join(parts)
    body = f"{clean_h}. {clean_s[:300]}".strip() if clean_s else clean_h
    return f"{prefix} | {body}"[:900]


def normalize_embedding(vec: list[float], target_dim: Optional[int] = None) -> Optional[list[float]]:
    """Optionally truncate (Matryoshka), L2-normalize, and round an embedding vector."""
    if not vec:
        return None
    if target_dim and len(vec) > target_dim:
        vec = vec[:target_dim]
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 1e-9:
        return None
    return [round(float(x) / norm, 5) for x in vec]


def cosine_similarity_vectors(vec_a: Optional[list[float]], vec_b: Optional[list[float]]) -> Optional[float]:
    """Compute cosine similarity in [-1, 1] between two dense vectors of equal length."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return None
    dot = 0.0
    na = 0.0
    nb = 0.0
    for a, b in zip(vec_a, vec_b):
        fa, fb = float(a), float(b)
        dot += fa * fb
        na += fa * fa
        nb += fb * fb
    denom = math.sqrt(na) * math.sqrt(nb)
    if denom <= 1e-9:
        return None
    return max(-1.0, min(1.0, dot / denom))


class NewsEmbedder:
    """Async embedding client and periodic background backfill worker for NewsEvent.embedding."""

    def __init__(self):
        self._logged_disabled = False
        self.last_error: Optional[str] = None

    async def run_periodic(self):
        await asyncio.sleep(35)
        while True:
            try:
                if not is_embedding_configured():
                    if not self._logged_disabled:
                        logger.info(
                            "NewsEmbedder inactive (no embedding/LLM API key configured); "
                            "analog matching using local TF-IDF + structured similarity."
                        )
                        self._logged_disabled = True
                else:
                    stats = await self.backfill_missing_embeddings(
                        batch_size=DEFAULT_BATCH_SIZE,
                        max_events=MAX_EVENTS_PER_RUN,
                    )
                    if stats["embedded"] > 0:
                        logger.info(
                            f"NewsEmbedder: embedded {stats['embedded']} event(s) "
                            f"(remaining_checked={stats['checked']})."
                        )
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"NewsEmbedder run failed (non-fatal): {type(e).__name__}: {e}")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def embed_texts(
        self,
        texts: list[str],
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[Optional[list[float]]]:
        """Embed a batch of texts using the configured provider. Returns list aligned with ``texts``."""
        self.last_error = None
        if not texts or not is_embedding_configured():
            return [None] * len(texts)

        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(timeout=30.0)

        try:
            provider = _effective_provider()
            if provider == "gemini":
                return await self._embed_gemini(client, texts)
            return await self._embed_openai(client, texts)
        except httpx.HTTPStatusError as e:
            body = (e.response.text or "")[:240].replace("\n", " ")
            self.last_error = f"HTTP {e.response.status_code} ({_effective_provider()}): {body}"
            logger.warning(f"NewsEmbedder API batch failed (non-fatal): {self.last_error}")
            return [None] * len(texts)
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            logger.warning(f"NewsEmbedder API batch failed (non-fatal): {self.last_error}")
            return [None] * len(texts)
        finally:
            if own_client:
                await client.aclose()

    async def embed_single(
        self,
        text: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> Optional[list[float]]:
        """Embed a single text string, returning None if unconfigured or on error."""
        if not text or not is_embedding_configured():
            return None
        res = await self.embed_texts([text], client=client)
        return res[0] if res else None

    async def _embed_openai(
        self,
        client: httpx.AsyncClient,
        texts: list[str],
    ) -> list[Optional[list[float]]]:
        api_key = _effective_api_key()
        model = (settings.NEWS_EMBEDDING_MODEL or "text-embedding-3-small").strip()
        base_url = (
            settings.NEWS_EMBEDDING_BASE_URL
            or settings.NEWS_LLM_BASE_URL
            or "https://api.openai.com/v1"
        ).rstrip("/")
        dim = int(settings.NEWS_EMBEDDING_DIM or 512)

        payload: dict = {"model": model, "input": texts}
        if "text-embedding-3" in model and dim > 0:
            payload["dimensions"] = dim

        resp = await client.post(
            f"{base_url}/embeddings",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data") or []
        out: list[Optional[list[float]]] = [None] * len(texts)
        for item in items:
            idx = item.get("index")
            vec = item.get("embedding")
            if isinstance(idx, int) and 0 <= idx < len(out) and isinstance(vec, list):
                out[idx] = normalize_embedding(vec, target_dim=dim)
        return out

    async def _embed_gemini(
        self,
        client: httpx.AsyncClient,
        texts: list[str],
    ) -> list[Optional[list[float]]]:
        api_key = _effective_api_key()
        model = (settings.NEWS_EMBEDDING_MODEL or "gemini-embedding-001").strip()
        model_path = model if model.startswith("models/") else f"models/{model}"
        dim = int(settings.NEWS_EMBEDDING_DIM or 512)

        url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:batchEmbedContents"
        requests_payload = [
            {
                "model": model_path,
                "content": {"parts": [{"text": t}]},
                "taskType": "SEMANTIC_SIMILARITY",
                **({"outputDimensionality": dim} if dim > 0 else {}),
            }
            for t in texts
        ]
        resp = await client.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={"requests": requests_payload},
        )
        resp.raise_for_status()
        data = resp.json()
        embeddings = data.get("embeddings") or []
        out: list[Optional[list[float]]] = [None] * len(texts)
        for idx, item in enumerate(embeddings[: len(texts)]):
            vec = item.get("values") if isinstance(item, dict) else None
            if isinstance(vec, list):
                out[idx] = normalize_embedding(vec, target_dim=dim)
        return out

    async def backfill_missing_embeddings(
        self,
        batch_size: int = DEFAULT_BATCH_SIZE,
        max_events: int = MAX_EVENTS_PER_RUN,
    ) -> dict:
        """Populate ``NewsEvent.embedding`` for recent & historical events where it is NULL."""
        if not is_embedding_configured():
            return {"checked": 0, "embedded": 0}

        checked = 0
        embedded = 0
        self.last_error = None

        async with async_session() as session:
            rows = list(
                (
                    await session.execute(
                        select(NewsEvent)
                        .where(
                            or_(
                                NewsEvent.embedding.is_(None),
                                func.jsonb_typeof(NewsEvent.embedding) != "array",
                            )
                        )
                        .order_by(NewsEvent.first_seen_at.desc())
                        .limit(max_events)
                    )
                ).scalars().all()
            )
            if not rows:
                return {"checked": 0, "embedded": 0}

            checked = len(rows)
            async with httpx.AsyncClient(timeout=30.0) as client:
                for start in range(0, len(rows), batch_size):
                    chunk = rows[start : start + batch_size]
                    texts = [
                        build_embedding_text(
                            headline=ev.headline,
                            summary=ev.summary,
                            event_type=ev.event_type,
                            chokepoints=ev.chokepoints,
                            entities=ev.entities,
                        )
                        for ev in chunk
                    ]
                    vecs = await self.embed_texts(texts, client=client)
                    batch_ok = 0
                    for ev, vec in zip(chunk, vecs):
                        if vec is not None:
                            ev.embedding = vec
                            embedded += 1
                            batch_ok += 1
                    if batch_ok == 0:
                        # Stop early on auth/quota error instead of hammering the API
                        break
            await session.commit()

        result: dict = {"checked": checked, "embedded": embedded}
        if self.last_error:
            result["error"] = self.last_error
        return result
