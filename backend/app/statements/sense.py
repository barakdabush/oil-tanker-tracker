"""Sentiment ("sense") of each statement's text.

Two sources, best first:

1. A small local model, if ``STATEMENTS_SENTIMENT_MODEL_DIR`` points to a folder with
   ``model.onnx``, ``tokenizer.json`` and ``sense.json``. It runs on CPU with onnxruntime
   (no PyTorch). Build the folder once with ``ml/export_sentiment.py`` (Hebrew:
   DictaBERT sentiment). ``sense.json`` says which languages it covers.
2. The tone word lists and speech verb of the packs (always available).

A statement gets ``sentiment`` (-1 negative .. +1 positive), ``sentiment_label``
(negative | neutral | positive) and ``sense_method`` (``rules`` or the model's name).
Sentiment is the tone of the sentence itself; ``stance`` is the speaker's attitude to
the target. "We will bring the hostages home" is positive whoever it is about.

Re-score stored statements after installing or changing the model:

    python -m app.statements.sense --rescore
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from app.config import settings

logger = logging.getLogger(__name__)

RULES = "rules"
NEUTRAL_BAND = 0.25  # |score| below this is neutral
BATCH = 32


@dataclass
class Sense:
    sentiment: float
    label: str
    method: str


def label_for(score: float) -> str:
    if score <= -NEUTRAL_BAND:
        return "negative"
    if score >= NEUTRAL_BAND:
        return "positive"
    return "neutral"


def rule_sense(rule_score: float) -> Sense:
    s = round(max(-1.0, min(1.0, rule_score)), 3)
    return Sense(s, label_for(s), RULES)


class SentimentModel:
    """ONNX sequence classifier with three labels (negative / neutral / positive)."""

    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        meta = json.loads((folder / "sense.json").read_text(encoding="utf-8"))
        self.name: str = meta["name"][:32]
        self.languages: set[str] = set(meta.get("languages", ["he"]))
        labels = [str(x).lower() for x in meta["labels"]]  # in output order
        missing = {"negative", "positive"} - set(labels)
        if missing:
            raise ValueError(f"{folder}/sense.json labels lack {sorted(missing)}")
        self.neg, self.pos = labels.index("negative"), labels.index("positive")
        self.labels = labels
        max_len = int(meta.get("max_length", 128))

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_len)
        self.tokenizer.enable_padding(pad_id=int(meta.get("pad_id", 0)))
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(meta.get("threads", 2))
        self.session = ort.InferenceSession(str(folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def covers(self, language: str) -> bool:
        return language in self.languages

    def probabilities(self, texts: list[str]) -> np.ndarray:
        out = []
        for i in range(0, len(texts), BATCH):
            enc = self.tokenizer.encode_batch(texts[i : i + BATCH])
            feed = {
                "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
            }
            logits = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            z = np.exp(logits - logits.max(axis=1, keepdims=True))
            out.append(z / z.sum(axis=1, keepdims=True))
        return np.concatenate(out) if out else np.zeros((0, len(self.labels)))

    def score(self, texts: list[str]) -> list[Sense]:
        senses = []
        for p in self.probabilities(texts):
            s = round(float(p[self.pos] - p[self.neg]), 3)
            top = self.labels[int(p.argmax())]
            senses.append(Sense(s, top if top in ("negative", "neutral", "positive") else label_for(s), self.name))
        return senses


_MODEL: Optional[SentimentModel] = None
_MODEL_KEY: Optional[str] = None


def get_model(folder: Optional[str] = None) -> Optional[SentimentModel]:
    """The configured model, loaded once; None when not installed or broken (rules then)."""
    global _MODEL, _MODEL_KEY
    path = folder if folder is not None else settings.STATEMENTS_SENTIMENT_MODEL_DIR
    if not path:
        return None
    if _MODEL_KEY == path:
        return _MODEL
    _MODEL_KEY = path
    _MODEL = None
    p = Path(path)
    if not (p / "model.onnx").is_file():
        logger.warning("Sentiment model folder %s has no model.onnx; using word lists", p)
        return None
    try:
        _MODEL = SentimentModel(p)
        logger.info("Loaded sentiment model %s (%s)", _MODEL.name, ", ".join(sorted(_MODEL.languages)))
    except Exception as e:  # a broken model must not stop extraction
        logger.warning("Could not load sentiment model from %s: %s: %s", p, type(e).__name__, e)
    return _MODEL


def score_senses(items: list[tuple[str, str, float]], model: Optional[SentimentModel] = None) -> list[Sense]:
    """``items``: (text, language, rule score). Model where it covers the language, else rules."""
    model = model if model is not None else get_model()
    out = [rule_sense(r) for _, _, r in items]
    if model is None:
        return out
    idx = [i for i, (t, lang, _) in enumerate(items) if t and model.covers(lang)]
    if idx:
        for i, s in zip(idx, model.score([items[i][0] for i in idx])):
            out[i] = s
    return out


async def score_senses_async(items: list[tuple[str, str, float]]) -> list[Sense]:
    model = get_model()
    if model is None:
        return score_senses(items, None)
    return await asyncio.to_thread(score_senses, items, model)


async def rescore(only_language: Optional[str] = None, chunk: int = 2000, stale_only: bool = False) -> dict:
    """Recompute sentiment of stored statements the current model covers (or with rules).

    ``stale_only``: just the ones not yet scored by the current model (or never scored).
    The worker runs this at start, so installing or updating the model needs no command."""
    from sqlalchemy import or_, select, update

    from app.database import async_session
    from app.models.statements import Statement

    model = get_model()
    method = model.name if model else RULES
    done = 0
    last_id = 0
    while True:
        async with async_session() as session:
            q = select(Statement.id, Statement.quote, Statement.language, Statement.stance).where(Statement.id > last_id)
            if only_language:
                q = q.where(Statement.language == only_language)
            if stale_only and model is not None:
                q = q.where(
                    Statement.language.in_(sorted(model.languages)),
                    or_(Statement.sense_method.is_(None), Statement.sense_method != model.name),
                )
            elif stale_only:
                q = q.where(Statement.sentiment.is_(None))
            rows = (await session.execute(q.order_by(Statement.id).limit(chunk))).all()
            if not rows:
                break
            senses = await score_senses_async([(r.quote, r.language, r.stance) for r in rows])
            await session.execute(
                update(Statement),
                [
                    {"id": r.id, "sentiment": s.sentiment, "sentiment_label": s.label, "sense_method": s.method}
                    for r, s in zip(rows, senses)
                ],
            )
            await session.commit()
            done += len(rows)
            last_id = rows[-1].id
            if not stale_only or done % 20000 < chunk:
                logger.info("rescored %d statements (%s)", done, method)
    if stale_only and done:
        logger.info("rescored %d statements with %s", done, method)
    return {"statements": done, "method": method}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rescore", action="store_true", help="recompute sentiment of stored statements")
    ap.add_argument("--language", help="only statements in this language (he/en)")
    ap.add_argument("--text", nargs="*", help="score these sentences and print the result")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.text:
        from app.statements.extractor import detect_language

        for t, s in zip(args.text, score_senses([(t, detect_language(t), 0.0) for t in args.text])):
            print(f"{s.sentiment:+.2f} {s.label:8} [{s.method}] {t}")
    if args.rescore:
        print(asyncio.run(rescore(args.language)))


if __name__ == "__main__":
    main()
