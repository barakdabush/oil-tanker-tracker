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

The model never stays loaded in the worker or API: extraction stores word-list
sentiment, then the worker upgrades statements with the model in a short-lived child
process when the server has free memory (``upgrade_with_model``). Re-score everything:

    python -m app.statements.sense --rescore
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from app.config import settings

logger = logging.getLogger(__name__)

RULES = "rules"
NEUTRAL_BAND = 0.25  # |score| below this is neutral
BATCH = 8  # small batches keep peak memory low
MAX_TOKENS = 64  # headlines and quotes are short
CHECK_TOLERANCE = 0.35  # max sentiment difference from the scores stored at build time
CHECK_FAILED_EXIT = 3  # child exit code: the model failed its check sentences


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
        self.checks: list[dict] = list(meta.get("checks") or [])
        max_len = min(int(meta.get("max_length", 128)), MAX_TOKENS)

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_len)
        self.tokenizer.enable_padding(pad_id=int(meta.get("pad_id", 0)))
        opts = ort.SessionOptions()
        # Small and steady over fast: the worker shares the server with everything else.
        opts.intra_op_num_threads = int(meta.get("threads", 1))
        opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False  # the arena keeps peak buffers forever
        opts.enable_mem_pattern = False
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        opts.add_session_config_entry("session.disable_prepacking", "1")  # no second copy of the weights
        self.session = ort.InferenceSession(str(folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def self_check(self) -> list[str]:
        """Problems found re-scoring the check sentences stored at build time (empty: fine).

        A model whose int8 maths goes wrong on this CPU, or a broken build, fails here
        instead of quietly storing wrong sentiment."""
        if not self.checks:
            return ["sense.json has no check sentences (built by an old ml/export_sentiment.py)"]
        problems = []
        for c in self.checks:
            got = self.score([c["text"]])[0]  # one at a time, as they were built
            if got.label != c["label"] or abs(got.sentiment - float(c["sentiment"])) > CHECK_TOLERANCE:
                problems.append(f"{c['text']!r}: {got.label} {got.sentiment:+.2f}, built as {c['label']} {float(c['sentiment']):+.2f}")
        return problems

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


def score_senses(items: list[tuple[str, str, float]], model: Optional[SentimentModel] = None) -> list[Sense]:
    """``items``: (text, language, rule score). ``model`` where it covers the language, else rules.

    Extraction calls this without a model: the model never runs inside the worker or API
    process (see :func:`upgrade_with_model`)."""
    out = [rule_sense(r) for _, _, r in items]
    if model is None:
        return out
    idx = [i for i, (t, lang, _) in enumerate(items) if t and model.covers(lang)]
    if idx:
        for i, s in zip(idx, model.score([items[i][0] for i in idx])):
            out[i] = s
    return out


# ── Running the model without keeping it in memory ─────────────────────────
# The model needs ~400 MB while it runs (STATEMENTS_SENTIMENT_MIN_FREE_MB keeps ~200 MB
# spare). It runs in a short-lived child process that
# exits when done, so the worker never holds that memory, and only when the server has
# room: otherwise statements keep their word-list sentiment until a later cycle.

CHILD_TIMEOUT_S = 900
CHILD_MAX_VIRTUAL_MB = 1536  # the child needs ~830 MB address space, ~400 MB resident


def _limit_child() -> None:
    """Runs in the child before the model loads: if memory still runs out, the kernel kills
    this process first (not the worker, API or database), and it can never grow past
    ``CHILD_MAX_VIRTUAL_MB``. Either way the worker keeps word-list sentiment and retries."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass
    try:
        import resource

        cap = CHILD_MAX_VIRTUAL_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except (ImportError, ValueError, OSError):
        pass

_refused: Optional[str] = None  # set when the model failed its check: not retried until restart


def model_info(folder: Optional[str] = None) -> Optional[dict]:
    """``{"name", "languages", "dir"}`` of the installed model, without loading it."""
    path = folder if folder is not None else settings.STATEMENTS_SENTIMENT_MODEL_DIR
    if not path:
        return None
    p = Path(path)
    try:
        if not (p / "model.onnx").is_file():
            return None
        meta = json.loads((p / "sense.json").read_text(encoding="utf-8"))
        return {"name": str(meta["name"])[:32], "languages": sorted(meta.get("languages", ["he"])), "dir": str(p)}
    except (OSError, ValueError, KeyError):
        return None


def memory_available_mb() -> Optional[int]:
    """Free memory of the machine (Linux MemAvailable), None when unknown."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


async def _score_in_child(texts: list[str], folder: str) -> Optional[list[Sense]]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.statements.sense", "--score-stdin", "--model-dir", folder,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        preexec_fn=_limit_child,
        cwd=str(Path(__file__).resolve().parents[2]),  # the folder holding the app package
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(json.dumps(texts).encode()), CHILD_TIMEOUT_S)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        logger.warning("Sentiment model took over %ss; keeping word-list sentiment for now", CHILD_TIMEOUT_S)
        return None
    if proc.returncode == CHECK_FAILED_EXIT:
        global _refused
        _refused = err.decode(errors="replace").strip()[-500:] or "failed its check sentences"
        logger.error("Sentiment model refused, keeping word-list sentiment: %s", _refused)
        return None
    if proc.returncode != 0:
        tail = err.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        logger.warning("Sentiment model process failed (exit %s): %s", proc.returncode, tail[0][:300])
        return None
    rows = json.loads(out)
    if len(rows) != len(texts):
        logger.warning("Sentiment model returned %d results for %d texts", len(rows), len(texts))
        return None
    return [Sense(float(a), str(b), str(c)) for a, b, c in rows]


async def upgrade_with_model(chunk: int = 2000, full: bool = False) -> dict:
    """Score statements the installed model covers but has not scored yet (``full``: all of them).

    One child process per chunk. Stops early, leaving the rest for the next cycle, when
    free memory is below ``STATEMENTS_SENTIMENT_MIN_FREE_MB`` or the model fails."""
    from sqlalchemy import or_, select, update

    from app.database import async_session
    from app.models.statements import Statement

    info = model_info()
    if info is None:
        return {"statements": 0, "pending": False, "reason": "no model"}
    if _refused:
        return {"statements": 0, "pending": False, "reason": "model refused"}
    done, last_id = 0, 0
    while True:
        async with async_session() as session:
            q = select(Statement.id, Statement.quote).where(
                Statement.id > last_id, Statement.language.in_(info["languages"])
            )
            if not full:
                q = q.where(or_(Statement.sense_method.is_(None), Statement.sense_method != info["name"]))
            rows = (await session.execute(q.order_by(Statement.id).limit(chunk))).all()
            if not rows:
                break
            free = memory_available_mb()
            if free is not None and free < settings.STATEMENTS_SENTIMENT_MIN_FREE_MB:
                logger.info("Sentiment model postponed: %d MB free (needs %d)", free, settings.STATEMENTS_SENTIMENT_MIN_FREE_MB)
                return {"statements": done, "pending": True, "reason": "low memory"}
            senses = await _score_in_child([r.quote for r in rows], info["dir"])
            if senses is None and _refused:
                return {"statements": done, "pending": False, "reason": "model refused"}
            if senses is None:
                return {"statements": done, "pending": True, "reason": "model failed"}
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
    if done:
        logger.info("Sentiment model %s scored %d statement(s)", info["name"], done)
    return {"statements": done, "pending": False, "reason": "done"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rescore", action="store_true", help="re-score all stored statements the model covers")
    ap.add_argument("--text", nargs="*", help="score these sentences and print the result")
    ap.add_argument("--check", action="store_true", help="check the installed model on this machine")
    ap.add_argument("--score-stdin", action="store_true", help=argparse.SUPPRESS)  # child process mode
    ap.add_argument("--model-dir", help=argparse.SUPPRESS)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")  # stderr
    if args.score_stdin:
        texts = json.loads(sys.stdin.read())
        model = SentimentModel(Path(args.model_dir))
        problems = model.self_check()
        if problems:
            sys.stderr.write("model failed its check sentences: " + "; ".join(problems) + "\n")
            sys.exit(CHECK_FAILED_EXIT)
        sys.stdout.write(json.dumps([[s.sentiment, s.label, s.method] for s in model.score(texts)]))
        return
    if args.check:
        info = model_info()
        if info is None:
            sys.exit("no model installed (STATEMENTS_SENTIMENT_MODEL_DIR)")
        problems = SentimentModel(Path(info["dir"])).self_check()
        print("\n".join(problems) if problems else f"{info['name']}: all check sentences agree")
        sys.exit(CHECK_FAILED_EXIT if problems else 0)
    if args.text:
        from app.statements.extractor import detect_language

        info = model_info()
        model = SentimentModel(Path(info["dir"])) if info else None
        for t, s in zip(args.text, score_senses([(t, detect_language(t), 0.0) for t in args.text], model)):
            print(f"{s.sentiment:+.2f} {s.label:8} [{s.method}] {t}")
    if args.rescore:
        print(asyncio.run(upgrade_with_model(full=True)))


if __name__ == "__main__":
    main()
