"""Finds the past news events most like a headline, and what the oil price really did after them.

History only, never a forecast (docs/news-similar-events.md). Past events are ``news_events`` with their stored
``news_event_price_impacts`` (Brent ``BZ=F`` and WTI ``CL=F``).

Similarity:
- Default (no API key): TF-IDF (single words and pairs) cosine similarity, blended with the straits, the names,
  the category and the direction of the news.
- When both events have a stored ``embedding``, its cosine similarity replaces TF-IDF for the text.

Only events that started at least ``MIN_ANALOG_GAP_DAYS`` before the headline count, with a move that was known by then.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.news import NewsEvent, NewsEventPriceImpact
from app.schemas.news import SimilarEventWindow, SimilarNewsAnalog, SimilarPastEvents
from app.services.heavy_reports import run_heavy
from app.services.news_clusterer import (
    EVENT_CATEGORIES,
    clean_news_text,
    is_commentary_headline,
    normalize_domain_token,
)
from app.services.similar_event_history import summarize_similar_event_moves

HISTORY_HORIZONS: tuple[tuple[str, int, str], ...] = (
    ("4h", 4, "ret_4h"),
    ("24h", 24, "ret_24h"),
    ("3d", 72, "ret_3d"),
    ("7d", 168, "ret_7d"),
)

MIN_ANALOG_SIMILARITY = 0.22
MIN_DENSE_ANALOG_SIMILARITY = 0.35
MIN_ANALOG_GAP_DAYS = 7
DENSE_COSINE_FLOOR = 0.55
DENSE_COSINE_CEIL = 0.96
OPPOSITE_DIRECTION_PENALTY = 0.45
MAX_ANALOGS = 12
TOP_ANALOGS_RETURNED = 5

_RE_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "for", "of", "in", "on", "to", "at", "by", "from",
    "with", "as", "is", "are", "was", "were", "be", "been", "being", "that", "this",
    "it", "its", "into", "over", "after", "amid", "says", "said", "report", "reports",
    "news", "update", "new", "more", "will", "has", "have", "had", "not", "but", "about",
    "than", "how", "what", "who", "why", "when", "where", "after", "before", "under",
})


@dataclass
class HistoricalEventRecord:
    """In-memory representation of a NewsEvent + its materialized price reactions."""

    id: int
    headline: str
    summary: str
    event_type: str
    chokepoints: tuple[str, ...]
    entities: tuple[str, ...]
    first_seen_at: datetime
    market_aligned_at: datetime
    effective_direction: float
    embedding: Optional[list[float]] = None
    # Horizon -> raw log-return (e.g., 0.015 for ~+1.5%)
    returns: dict[str, float] = field(default_factory=dict)
    price_t0: Optional[float] = None


def _label_for_category(code: str) -> str:
    spec = EVENT_CATEGORIES.get(code)
    return spec.label if spec else code.replace("_", " ").title()


def _extract_ngrams(text: str) -> list[str]:
    """Extract cleaned, synonym-normalized unigrams + bigrams for TF-IDF similarity."""
    cleaned = clean_news_text(text or "").lower()
    raw_tokens = [
        normalize_domain_token(t)
        for t in _RE_TOKEN.findall(cleaned)
        if len(t) >= 3 and t not in _STOPWORDS and not t.isdigit()
    ]
    if not raw_tokens:
        return []
    bigrams = [f"{raw_tokens[i]}_{raw_tokens[i + 1]}" for i in range(len(raw_tokens) - 1)]
    return raw_tokens + bigrams


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _cosine_sparse(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = sum(val * vec_b[k] for k, val in vec_a.items() if k in vec_b)
    return max(0.0, min(1.0, dot))


def _cosine_dense(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Compute calibrated [0, 1] semantic similarity from dense embedding cosine."""
    na = float(np.linalg.norm(vec_a))
    nb = float(np.linalg.norm(vec_b))
    if na <= 1e-9 or nb <= 1e-9:
        return 0.0
    cos = float(np.dot(vec_a, vec_b) / (na * nb))
    # News embedding cosines typically cluster in [0.42, 0.90]; rescale to [0, 1]
    calibrated = (cos - DENSE_COSINE_FLOOR) / (DENSE_COSINE_CEIL - DENSE_COSINE_FLOOR)
    return max(0.0, min(1.0, calibrated))


def _to_pct(log_ret: Optional[float]) -> Optional[float]:
    if log_ret is None:
        return None
    return round((math.exp(log_ret) - 1.0) * 100.0, 2)


class NewsAnalogMemory:
    """In-memory similarity index over historical NewsEvents and their oil price reactions."""

    def __init__(self, records: list[HistoricalEventRecord]):
        self.records = records
        self.by_id: dict[int, HistoricalEventRecord] = {r.id: r for r in records}

        # Build corpus IDF + L2-normalized TF-IDF vectors
        doc_freq: Counter[str] = Counter()
        term_counts: dict[int, Counter[str]] = {}
        self.commentary_ids: set[int] = set()
        for r in records:
            if is_commentary_headline(r.headline, r.summary):
                self.commentary_ids.add(r.id)
            grams = _extract_ngrams(f"{r.headline} {r.summary}")
            counts = Counter(grams)
            term_counts[r.id] = counts
            for term in counts.keys():
                doc_freq[term] += 1

        n_docs = max(1, len(records))
        self.idf: dict[str, float] = {
            term: math.log((n_docs + 1.0) / (df + 1.0)) + 1.0
            for term, df in doc_freq.items()
        }

        self.tfidf_vecs: dict[int, dict[str, float]] = {}
        self.dense_vecs: dict[int, np.ndarray] = {}
        for r in records:
            vec = self._vectorize_counts(term_counts[r.id])
            self.tfidf_vecs[r.id] = vec
            if r.embedding and len(r.embedding) >= 8:
                self.dense_vecs[r.id] = np.asarray(r.embedding, dtype=np.float32)

    def _vectorize_counts(self, counts: Counter[str]) -> dict[str, float]:
        if not counts:
            return {}
        weighted = {
            term: (1.0 + math.log(cnt)) * self.idf.get(term, 1.0)
            for term, cnt in counts.items()
        }
        norm = math.sqrt(sum(v * v for v in weighted.values()))
        if norm <= 1e-9:
            return {}
        return {term: val / norm for term, val in weighted.items()}

    def _similarity(
        self,
        target: HistoricalEventRecord,
        candidate: HistoricalEventRecord,
    ) -> tuple[float, str]:
        """Compute hybrid [0, 1] similarity between target and historical candidate."""
        t_dense = self.dense_vecs.get(target.id)
        c_dense = self.dense_vecs.get(candidate.id)
        cp_sim = _jaccard(target.chokepoints, candidate.chokepoints)
        ent_sim = _jaccard(target.entities, candidate.entities)
        cat_sim = 1.0 if target.event_type == candidate.event_type else 0.0
        dir_sim = max(0.0, (1.0 + target.effective_direction * candidate.effective_direction) / 2.0)

        if t_dense is not None and c_dense is not None and t_dense.shape == c_dense.shape:
            text_sim = _cosine_dense(t_dense, c_dense)
            mode = "dense_embedding"
            sim = (
                0.60 * text_sim
                + 0.15 * cp_sim
                + 0.10 * ent_sim
                + 0.05 * cat_sim
                + 0.10 * dir_sim
            )
        else:
            text_sim = _cosine_sparse(
                self.tfidf_vecs.get(target.id, {}),
                self.tfidf_vecs.get(candidate.id, {}),
            )
            mode = "hybrid_tfidf_structured"
            sim = (
                0.50 * text_sim
                + 0.15 * cp_sim
                + 0.15 * ent_sim
                + 0.10 * cat_sim
                + 0.10 * dir_sim
            )

        # Strongly penalize opposite-polarity pairs on the same topic (e.g. "reopen Hormuz" vs "blockade Hormuz")
        if target.effective_direction * candidate.effective_direction <= -0.15:
            sim *= OPPOSITE_DIRECTION_PENALTY

        return round(max(0.0, min(1.0, sim)), 4), mode

    def history_for_event(
        self,
        event: HistoricalEventRecord,
        symbol: str = "BZ=F",
        reference_time: Optional[datetime] = None,
    ) -> SimilarPastEvents:
        """What the oil price did after the past events most like ``event``, and after ``event`` itself so far."""
        now = reference_time or datetime.now(timezone.utc)
        newest_start = event.market_aligned_at - timedelta(days=MIN_ANALOG_GAP_DAYS)

        # Only independent earlier events with a known price move, without commentary
        scored: list[tuple[float, HistoricalEventRecord]] = []
        used_dense = False
        for cand in self.records:
            if (
                cand.id == event.id
                or cand.market_aligned_at > newest_start
                or cand.id in self.commentary_ids
                or not cand.returns
            ):
                continue
            sim, mode = self._similarity(event, cand)
            is_dense = mode == "dense_embedding"
            if sim >= (MIN_DENSE_ANALOG_SIMILARITY if is_dense else MIN_ANALOG_SIMILARITY):
                used_dense = used_dense or is_dense
                scored.append((sim, cand))

        scored.sort(key=lambda match: match[0], reverse=True)
        closest = scored[:MAX_ANALOGS]

        # A weekend headline starts when the market opens, which can still be ahead of us
        known_until = min(now, event.market_aligned_at)
        horizons: dict[str, SimilarEventWindow] = {}
        for h_code, h_hours, _ in HISTORY_HORIZONS:
            window = timedelta(hours=h_hours)
            is_over = event.market_aligned_at + window <= now
            horizons[h_code] = SimilarEventWindow(
                horizon=h_code,
                is_over=is_over,
                actual_return_pct=_to_pct(event.returns.get(h_code)) if is_over else None,
                history=summarize_similar_event_moves(
                    (cand.market_aligned_at, cand.returns[h_code])
                    for _, cand in closest
                    if h_code in cand.returns and cand.market_aligned_at + window <= known_until
                ),
            )

        return SimilarPastEvents(
            symbol=symbol,
            similarity_mode="dense_embedding" if used_dense else "hybrid_tfidf_structured",
            anchored_at=event.market_aligned_at,
            price_t0=round(event.price_t0, 2) if event.price_t0 else None,
            horizons=horizons,
            analogs=[
                SimilarNewsAnalog(
                    event_id=cand.id,
                    headline=clean_news_text(cand.headline) or cand.headline,
                    event_type=cand.event_type,
                    event_type_label=_label_for_category(cand.event_type),
                    first_seen_at=cand.first_seen_at,
                    similarity=round(sim, 3),
                    ret_4h_pct=_to_pct(cand.returns.get("4h")),
                    ret_24h_pct=_to_pct(cand.returns.get("24h")),
                    ret_3d_pct=_to_pct(cand.returns.get("3d")),
                    ret_7d_pct=_to_pct(cand.returns.get("7d")),
                )
                for sim, cand in closest[:TOP_ANALOGS_RETURNED]
            ],
        )

    def history_for_events(
        self,
        events: list[HistoricalEventRecord],
        symbol: str,
        reference_time: datetime,
    ) -> list[SimilarPastEvents]:
        """The history of every event in turn. Slow: each one is compared with the whole memory."""
        return [self.history_for_event(e, symbol=symbol, reference_time=reference_time) for e in events]


async def build_news_analog_memory(
    db: AsyncSession,
    symbol: str = "BZ=F",
    lookback_days: int = 1825,
) -> NewsAnalogMemory:
    """Load past news events with the oil price moves after them into a NewsAnalogMemory."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    events = list(
        (
            await db.execute(
                select(NewsEvent)
                .where(NewsEvent.first_seen_at >= cutoff)
                .order_by(NewsEvent.first_seen_at.desc())
                .limit(10000)
            )
        ).scalars().all()
    )

    event_ids = [e.id for e in events]
    impacts_by_id: dict[int, NewsEventPriceImpact] = {}
    if event_ids:
        imp_rows = (
            await db.execute(
                select(NewsEventPriceImpact).where(
                    NewsEventPriceImpact.event_id.in_(event_ids),
                    NewsEventPriceImpact.symbol == symbol,
                )
            )
        ).scalars().all()
        impacts_by_id = {imp.event_id: imp for imp in imp_rows}

    records: list[HistoricalEventRecord] = []
    for e in events:
        imp = impacts_by_id.get(e.id)
        returns: dict[str, float] = {}
        price_t0 = None
        if imp is not None:
            price_t0 = float(imp.price_t0) if imp.price_t0 is not None else None
            for h_code, _, ret_col in HISTORY_HORIZONS:
                val = getattr(imp, ret_col, None)
                if val is not None:
                    returns[h_code] = float(val)
        records.append(
            HistoricalEventRecord(
                id=e.id,
                headline=e.headline,
                summary=e.summary or "",
                event_type=e.event_type,
                chokepoints=tuple(e.chokepoints or ()),
                entities=tuple(e.entities or ()),
                first_seen_at=e.first_seen_at,
                market_aligned_at=e.market_aligned_at,
                effective_direction=float(e.effective_direction or 0.0),
                embedding=e.embedding if isinstance(e.embedding, list) else None,
                returns=returns,
                price_t0=price_t0,
            )
        )

    return await run_heavy(NewsAnalogMemory, records=records)
