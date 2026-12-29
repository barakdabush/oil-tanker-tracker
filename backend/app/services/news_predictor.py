"""Similarity-based News Memory & Per-Event Oil Price Predictor.

Learns from historical ``news_events`` paired with materialized ``news_event_price_impacts``
(Brent ``BZ=F`` and WTI ``CL=F``) to predict the expected price move, confidence band,
and peak time window (4h / 24h / 3d / 7d) whenever a new event arrives.

Similarity engine:
- Default (zero external API keys): hybrid TF-IDF (unigrams + bigrams) cosine similarity
  blended with structured maritime metadata (chokepoints, entities, event_type, direction).
- Optional upgrade: if dense semantic ``embedding`` vectors are stored on both events,
  dense cosine similarity automatically replaces TF-IDF for the text component.

Strict anti-leakage:
- Only historical events whose ``market_aligned_at`` precedes the target event AND whose
  outcome horizon has matured before the reference time are eligible as analogs.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.news import NewsEvent, NewsEventPriceImpact, NewsImpactPrior
from app.schemas.news import EventPricePrediction, HorizonPrediction, SimilarNewsAnalog
from app.services.heavy_reports import run_heavy
from app.services.news_clusterer import (
    EVENT_CATEGORIES,
    clean_news_text,
    is_commentary_headline,
    normalize_domain_token,
)
from app.services.similar_event_history import summarize_similar_event_moves

PREDICTION_HORIZONS: tuple[tuple[str, int, str], ...] = (
    ("4h", 4, "ret_4h"),
    ("24h", 24, "ret_24h"),
    ("3d", 72, "ret_3d"),
    ("7d", 168, "ret_7d"),
)

DEFAULT_DAILY_VOL_PCT = 2.0
MIN_ANALOG_SIMILARITY = 0.22
MIN_DENSE_ANALOG_SIMILARITY = 0.35
MIN_ANALOG_GAP_DAYS = 7
DENSE_COSINE_FLOOR = 0.55
DENSE_COSINE_CEIL = 0.96
OPPOSITE_DIRECTION_PENALTY = 0.45
ANALOG_SHRINKAGE_WEIGHT = 2.0
ANALOG_Z_WINSORIZE = 2.75
PRE24H_CHASE_THRESHOLD_PCT = 1.0
MAX_ANALOGS = 12
TOP_ANALOGS_RETURNED = 5

# Strict evidence gates for calling a directional edge (otherwise emit neutral + expected swing)
MIN_DIRECTIONAL_ANALOGS = 2
MIN_DIRECTIONAL_AGREEMENT_PCT = 75.0
MIN_DIRECTIONAL_CONFIDENCE_PCT = 30.0
MIN_DIRECTIONAL_RETURN_PCT = 0.50
MIN_DIRECTIONAL_SNR = 0.38  # |expected_return_pct| / expected_swing_pct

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
    effective_severity: float
    prior_rank_score: float
    embedding: Optional[list[float]] = None
    # Horizon -> raw log-return (e.g., 0.015 for ~+1.5%)
    returns: dict[str, float] = field(default_factory=dict)
    vol_20d: Optional[float] = None
    price_t0: Optional[float] = None
    ret_pre_24h: Optional[float] = None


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

    def __init__(
        self,
        records: list[HistoricalEventRecord],
        priors_by_cat: Optional[dict[str, dict[str, float]]] = None,
    ):
        self.records = records
        self.by_id: dict[int, HistoricalEventRecord] = {r.id: r for r in records}
        # priors_by_cat[event_type][horizon] = mean_ret (log return)
        self.priors_by_cat: dict[str, dict[str, float]] = priors_by_cat or {}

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

    def predict_for_event(
        self,
        event: HistoricalEventRecord,
        symbol: str = "BZ=F",
        reference_time: Optional[datetime] = None,
    ) -> EventPricePrediction:
        """Predict oil price reaction for ``event`` using strictly prior matured analogs."""
        ref_t = reference_time or datetime.now(timezone.utc)
        sym_label = "Brent" if symbol == "BZ=F" else "WTI"
        analog_cutoff = event.market_aligned_at - timedelta(days=MIN_ANALOG_GAP_DAYS)

        # Strict anti-leakage + temporal cooldown:
        # Only independent historical events at least MIN_ANALOG_GAP_DAYS older, non-commentary, with matured outcomes
        scored: list[tuple[float, HistoricalEventRecord, str]] = []
        used_dense = False
        for cand in self.records:
            if cand.id == event.id:
                continue
            if cand.market_aligned_at > analog_cutoff:
                continue
            if cand.id in self.commentary_ids:
                continue
            if not cand.returns:
                continue
            sim, mode = self._similarity(event, cand)
            min_thresh = MIN_DENSE_ANALOG_SIMILARITY if mode == "dense_embedding" else MIN_ANALOG_SIMILARITY
            if sim >= min_thresh:
                if mode == "dense_embedding":
                    used_dense = True
                scored.append((sim, cand, mode))

        scored.sort(key=lambda x: x[0], reverse=True)
        top_matches = scored[:MAX_ANALOGS]

        # Volatility fallback for range estimation
        daily_vol_pct = (
            (event.vol_20d * 100.0)
            if (event.vol_20d and event.vol_20d > 1e-5)
            else DEFAULT_DAILY_VOL_PCT
        )

        horizons_out: dict[str, HorizonPrediction] = {}
        best_horizon = "24h"
        best_score = -1.0
        best_live_horizon: Optional[str] = None
        best_live_score = -1.0
        base_price = event.price_t0 if (event.price_t0 is not None and event.price_t0 > 0) else None

        pre_24h_pct = (
            (math.exp(event.ret_pre_24h) - 1.0) * 100.0
            if event.ret_pre_24h is not None
            else None
        )

        for h_code, h_hours, _ in PREDICTION_HORIZONS:
            # Eligible analogs whose horizon matured before ref_t (and before event for backtest)
            maturity_cutoff = min(ref_t, event.market_aligned_at)
            eligible = [
                (sim, cand)
                for sim, cand, _ in top_matches
                if h_code in cand.returns
                and (cand.market_aligned_at + timedelta(hours=h_hours)) <= maturity_cutoff
            ]
            # For live recent events, also allow matured analogs whose outcome closed before ref_t
            if not eligible and ref_t > event.market_aligned_at:
                eligible = [
                    (sim, cand)
                    for sim, cand, _ in top_matches
                    if h_code in cand.returns
                    and (cand.market_aligned_at + timedelta(hours=h_hours)) <= ref_t
                ]

            prior_log_ret = self.priors_by_cat.get(event.event_type, {}).get(h_code)
            horizon_scale = math.sqrt(h_hours / 24.0)
            # Never fall back to rule-based direction (empirical correlation with returns is ~0)
            prior_pct = (math.exp(prior_log_ret) - 1.0) * 100.0 if prior_log_ret is not None else 0.0
            baseline_swing_pct = daily_vol_pct * horizon_scale * 0.80

            sim_sum = sum(s for s, _ in eligible)
            n_analogs = len(eligible)
            is_chasing = False
            if n_analogs > 0 and sim_sum > 1e-6:
                # Volatility-normalized, winsorized z-score aggregation so fat-tailed war/crash
                # analogs (e.g. +37% spikes) cannot hijack calm-regime forecasts.
                target_h_vol = daily_vol_pct * horizon_scale
                rescaled_rets: list[float] = []
                for _, cand in eligible:
                    raw_pct = (math.exp(cand.returns[h_code]) - 1.0) * 100.0
                    cand_vol = (
                        cand.vol_20d * 100.0
                        if (cand.vol_20d and cand.vol_20d > 1e-5)
                        else DEFAULT_DAILY_VOL_PCT
                    )
                    cand_h_vol = max(0.35, cand_vol * horizon_scale)
                    z_val = max(-ANALOG_Z_WINSORIZE, min(ANALOG_Z_WINSORIZE, raw_pct / cand_h_vol))
                    rescaled_rets.append(z_val * target_h_vol)

                # Sharper sim^2 weighting so high-similarity matches dominate weak ones
                weights = [s * s for s, _ in eligible]
                w_sum = sum(weights)
                analog_mean = sum(w * r for w, r in zip(weights, rescaled_rets)) / w_sum
                analog_abs_mean = sum(w * abs(r) for w, r in zip(weights, rescaled_rets)) / w_sum
                # Weighted std dev
                var = sum(w * ((r - analog_mean) ** 2) for w, r in zip(weights, rescaled_rets)) / w_sum
                analog_std = math.sqrt(max(0.0, var))

                # Empirical Bayes shrinkage toward category prior (direction) and baseline vol (swing)
                w_analog = sim_sum / (sim_sum + ANALOG_SHRINKAGE_WEIGHT)
                expected_pct = w_analog * analog_mean + (1.0 - w_analog) * prior_pct
                expected_swing_pct = max(
                    daily_vol_pct * horizon_scale * 0.50,
                    w_analog * analog_abs_mean + (1.0 - w_analog) * baseline_swing_pct,
                )

                # Pre-24h priced-in dampener: if oil already moved >= 1% in the same direction
                # before the headline hit, dampen expected continuation up to 35%.
                if (
                    pre_24h_pct is not None
                    and pre_24h_pct * expected_pct > 0
                    and abs(pre_24h_pct) >= PRE24H_CHASE_THRESHOLD_PCT
                ):
                    is_chasing = True
                    chase_ratio = min(1.0, (abs(pre_24h_pct) - PRE24H_CHASE_THRESHOLD_PCT) / 4.0)
                    expected_pct *= 1.0 - (0.15 + 0.20 * chase_ratio)

                # Directional agreement across analogs
                pred_sign = 1 if expected_pct >= 0 else -1
                agree = sum(
                    1
                    for r in rescaled_rets
                    if (r >= 0 and pred_sign > 0) or (r < 0 and pred_sign < 0)
                )
                agreement_pct = round((agree / n_analogs) * 100.0, 1)

                # Empirically calibrated confidence: cap agreement boost (extreme unanimity
                # often reflects crowded trending regimes) and discount high-rank crisis / chasing setups.
                avg_sim_h = sim_sum / n_analogs
                mass_factor = min(1.0, sim_sum / 4.0)
                agree_factor = min(0.68, max(0.25, agreement_pct / 100.0))
                raw_conf = 100.0 * (0.45 * mass_factor + 0.30 * agree_factor + 0.25 * avg_sim_h)
                if event.prior_rank_score >= 55.0:
                    raw_conf -= 14.0
                if is_chasing:
                    raw_conf -= 8.0
                if agreement_pct >= 85.0 and event.prior_rank_score >= 55.0:
                    raw_conf -= 6.0
                confidence_pct = round(min(88.0, max(18.0, raw_conf)), 1)
                spread = max(analog_std, daily_vol_pct * horizon_scale * 0.45)
            else:
                expected_pct = prior_pct * 0.5
                expected_swing_pct = baseline_swing_pct
                agreement_pct = None
                confidence_pct = 20.0 if prior_log_ret is not None else 12.0
                spread = daily_vol_pct * horizon_scale * 0.75

            expected_pct = round(max(-15.0, min(15.0, expected_pct)), 2)
            expected_swing_pct = round(max(0.2, min(15.0, expected_swing_pct)), 2)
            low_pct = round(max(-20.0, expected_pct - spread), 2)
            high_pct = round(min(20.0, expected_pct + spread), 2)

            target_at = event.market_aligned_at + timedelta(hours=h_hours)
            actual_log = event.returns.get(h_code)
            actual_pct = _to_pct(actual_log) if (actual_log is not None and target_at <= ref_t) else None
            is_matured = (target_at <= ref_t) or (actual_pct is not None)

            pred_price = round(base_price * (1.0 + expected_pct / 100.0), 2) if base_price is not None else None
            actual_price = (
                round(base_price * (1.0 + actual_pct / 100.0), 2)
                if (base_price is not None and actual_pct is not None)
                else None
            )
            error_pct = round(actual_pct - expected_pct, 2) if actual_pct is not None else None
            abs_error_pct = round(abs(error_pct), 2) if error_pct is not None else None
            direction_correct: Optional[bool] = None
            if actual_pct is not None:
                if abs(expected_pct) < 0.25:
                    direction_correct = abs(actual_pct) < 0.75
                else:
                    direction_correct = (expected_pct > 0 and actual_pct > 0) or (
                        expected_pct < 0 and actual_pct < 0
                    )

            hp = HorizonPrediction(
                horizon=h_code,
                expected_return_pct=expected_pct,
                expected_swing_pct=expected_swing_pct,
                range_low_pct=low_pct,
                range_high_pct=high_pct,
                confidence_pct=confidence_pct,
                directional_agreement_pct=agreement_pct,
                analog_count=n_analogs,
                target_at=target_at,
                is_matured=is_matured,
                predicted_price_usd=pred_price,
                actual_return_pct=actual_pct,
                actual_price_usd=actual_price,
                error_pct=error_pct,
                abs_error_pct=abs_error_pct,
                direction_correct=direction_correct,
                history=summarize_similar_event_moves(
                    (cand.market_aligned_at, cand.returns[h_code]) for _, cand in eligible
                ),
            )
            horizons_out[h_code] = hp

            # Peak horizon favors meaningful expected move backed by real analog confidence
            h_score = abs(expected_pct) * (confidence_pct / 100.0) * (1.0 if n_analogs > 0 else 0.35)
            if h_score > best_score:
                best_score = h_score
                best_horizon = h_code
            if not is_matured and h_score > best_live_score:
                best_live_score = h_score
                best_live_horizon = h_code

        peak = horizons_out[best_horizon]
        swing_val = peak.expected_swing_pct if peak.expected_swing_pct is not None else round(daily_vol_pct * 0.8, 2)
        snr = abs(peak.expected_return_pct) / max(swing_val, 1e-6)
        has_directional_edge = (
            peak.analog_count >= MIN_DIRECTIONAL_ANALOGS
            and (peak.directional_agreement_pct or 0.0) >= MIN_DIRECTIONAL_AGREEMENT_PCT
            and peak.confidence_pct >= MIN_DIRECTIONAL_CONFIDENCE_PCT
            and abs(peak.expected_return_pct) >= MIN_DIRECTIONAL_RETURN_PCT
            and snr >= MIN_DIRECTIONAL_SNR
        )
        if not has_directional_edge:
            direction = "neutral"
        elif peak.expected_return_pct > 0:
            direction = "bullish"
        else:
            direction = "bearish"

        top_analog_items: list[SimilarNewsAnalog] = [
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
            for sim, cand, _ in top_matches[:TOP_ANALOGS_RETURNED]
        ]

        avg_sim = (
            round(sum(s for s, _, _ in top_matches) / len(top_matches), 3)
            if top_matches
            else 0.0
        )

        sign_str = "+" if peak.expected_return_pct >= 0 else ""
        if has_directional_edge:
            agree_clause = (
                f" ({peak.directional_agreement_pct:.0f}% directional agreement)"
                if peak.directional_agreement_pct is not None
                else ""
            )
            narrative = (
                f"Based on {peak.analog_count} similar past event"
                f"{'s' if peak.analog_count != 1 else ''} (avg {avg_sim * 100:.0f}% match), "
                f"{sym_label} is projected {sign_str}{peak.expected_return_pct:.2f}% "
                f"(±{swing_val:.1f}% typical swing) over the next {best_horizon}{agree_clause}."
            )
        elif peak.analog_count > 0:
            agree_txt = (
                f", {peak.directional_agreement_pct:.0f}% agreement"
                if peak.directional_agreement_pct is not None
                else ""
            )
            narrative = (
                f"No directional edge across {peak.analog_count} similar past event"
                f"{'s' if peak.analog_count != 1 else ''}{agree_txt} — "
                f"expect ±{swing_val:.1f}% {sym_label} swing over the next {best_horizon}."
            )
        else:
            narrative = (
                f"No close historical analogs matured yet — no directional edge; "
                f"baseline {sym_label} swing is ±{swing_val:.1f}% over the next {best_horizon}."
            )

        return EventPricePrediction(
            symbol=symbol,
            peak_horizon=best_horizon,
            direction=direction,
            has_directional_edge=has_directional_edge,
            expected_return_pct=peak.expected_return_pct,
            expected_swing_pct=swing_val,
            range_low_pct=peak.range_low_pct,
            range_high_pct=peak.range_high_pct,
            confidence_pct=peak.confidence_pct,
            analog_count=peak.analog_count,
            avg_similarity=avg_sim,
            similarity_mode="dense_embedding" if used_dense else "hybrid_tfidf_structured",
            narrative=narrative,
            anchored_at=event.market_aligned_at,
            price_t0=round(base_price, 2) if base_price is not None else None,
            active_horizon=best_live_horizon or best_horizon,
            is_live=best_live_horizon is not None,
            horizons=horizons_out,
            analogs=top_analog_items,
        )

    def predict_for_events(
        self,
        events: list[HistoricalEventRecord],
        symbol: str,
        reference_time: datetime,
    ) -> list[EventPricePrediction]:
        """Predict every event in turn. Slow: each one is compared with the whole memory."""
        return [self.predict_for_event(e, symbol=symbol, reference_time=reference_time) for e in events]

    def evaluate_walkforward_accuracy(
        self,
        symbol: str = "BZ=F",
        sample_limit: int = 180,
    ) -> dict[str, dict]:
        """Strictly out-of-sample walk-forward backtest of NewsAnalogMemory across matured events.

        For each sampled historical event, predicts using ONLY prior matured events
        (``reference_time = event.market_aligned_at``) and compares against actual returns.
        """
        matured = [r for r in self.records if r.returns]
        matured.sort(key=lambda r: r.market_aligned_at)
        if len(matured) < 25:
            return {}

        # Skip the earliest 20% as warmup so analog memory has historical precedents
        warmup = max(20, len(matured) // 5)
        eval_pool = matured[warmup:]
        if len(eval_pool) > sample_limit:
            step = max(1, len(eval_pool) // sample_limit)
            eval_pool = eval_pool[::step][:sample_limit]

        buckets: dict[str, dict[str, list]] = {
            h: {"hits": [], "abs_err": [], "bull_rets": [], "bear_rets": []}
            for h in ("24h", "3d", "7d")
        }

        for ev in eval_pool:
            pred = self.predict_for_event(ev, symbol=symbol, reference_time=ev.market_aligned_at)
            for h_key in ("24h", "3d", "7d"):
                actual_log = ev.returns.get(h_key)
                hp = pred.horizons.get(h_key)
                if actual_log is None or hp is None or hp.analog_count == 0:
                    continue
                actual_pct = (math.exp(actual_log) - 1.0) * 100.0
                pred_pct = hp.expected_return_pct
                if abs(pred_pct) < 0.05:
                    continue
                hit = 1 if (pred_pct >= 0 and actual_pct >= 0) or (pred_pct < 0 and actual_pct < 0) else 0
                buckets[h_key]["hits"].append(hit)
                buckets[h_key]["abs_err"].append(abs(pred_pct - actual_pct))
                if pred_pct > 0:
                    buckets[h_key]["bull_rets"].append(actual_pct)
                else:
                    buckets[h_key]["bear_rets"].append(actual_pct)

        summary: dict[str, dict] = {}
        for h_key, b in buckets.items():
            n = len(b["hits"])
            if n == 0:
                continue
            summary[h_key] = {
                "samples": n,
                "hit_rate_pct": round((sum(b["hits"]) / n) * 100.0, 1),
                "mae_pct": round(sum(b["abs_err"]) / n, 2),
                "avg_actual_on_bullish_pct": round(sum(b["bull_rets"]) / len(b["bull_rets"]), 2) if b["bull_rets"] else None,
                "avg_actual_on_bearish_pct": round(sum(b["bear_rets"]) / len(b["bear_rets"]), 2) if b["bear_rets"] else None,
            }
        return summary


async def build_news_analog_memory(
    db: AsyncSession,
    symbol: str = "BZ=F",
    lookback_days: int = 1825,
    as_of_date: Optional[datetime] = None,
) -> NewsAnalogMemory:
    """Load historical NewsEvents, price impacts, and latest category priors into a NewsAnalogMemory.

    When ``as_of_date`` is provided, strictly filters both ``NewsEvent`` rows and ``NewsImpactPrior``
    priors to ``<= as_of_date`` so TF-IDF IDF weights and Empirical Bayes priors have zero future leakage.
    """
    ref_dt = as_of_date or datetime.now(timezone.utc)
    cutoff = ref_dt - timedelta(days=lookback_days)

    ev_query = select(NewsEvent).where(NewsEvent.first_seen_at >= cutoff)
    if as_of_date is not None:
        ev_query = ev_query.where(NewsEvent.first_seen_at <= as_of_date)

    events = list(
        (
            await db.execute(
                ev_query.order_by(NewsEvent.first_seen_at.desc()).limit(10000)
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

    # Latest category priors (<= as_of_date when replaying) for Empirical Bayes shrinkage
    prior_date_q = select(func.max(NewsImpactPrior.as_of_date)).where(
        NewsImpactPrior.symbol == symbol,
        NewsImpactPrior.region_scope == "global",
    )
    if as_of_date is not None:
        prior_date_q = prior_date_q.where(NewsImpactPrior.as_of_date <= as_of_date.date())
    latest_prior_date = (await db.execute(prior_date_q)).scalar()
    priors_by_cat: dict[str, dict[str, float]] = defaultdict(dict)
    if latest_prior_date is not None:
        pr_rows = (
            await db.execute(
                select(NewsImpactPrior).where(
                    NewsImpactPrior.as_of_date == latest_prior_date,
                    NewsImpactPrior.symbol == symbol,
                    NewsImpactPrior.region_scope == "global",
                )
            )
        ).scalars().all()
        for pr in pr_rows:
            if pr.mean_ret is not None and pr.sample_count >= 2:
                priors_by_cat[pr.event_type][pr.horizon] = float(pr.mean_ret)

    records: list[HistoricalEventRecord] = []
    for e in events:
        imp = impacts_by_id.get(e.id)
        returns: dict[str, float] = {}
        vol_20d = None
        price_t0 = None
        ret_pre_24h = None
        if imp is not None:
            vol_20d = imp.vol_20d_t0
            price_t0 = float(imp.price_t0) if imp.price_t0 is not None else None
            ret_pre_24h = float(imp.ret_pre_24h) if imp.ret_pre_24h is not None else None
            for h_code, _, ret_col in PREDICTION_HORIZONS:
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
                effective_severity=float(e.effective_severity or 0.3),
                prior_rank_score=float(e.prior_rank_score or 0.0),
                embedding=e.embedding if isinstance(e.embedding, list) else None,
                returns=returns,
                vol_20d=vol_20d,
                price_t0=price_t0,
                ret_pre_24h=ret_pre_24h,
            )
        )

    return await run_heavy(NewsAnalogMemory, records=records, priors_by_cat=dict(priors_by_cat))
