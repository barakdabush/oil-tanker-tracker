"""Build the local sentiment model folder used by the statements pipeline.

Downloads a sentiment classifier from the Hugging Face hub, exports it to ONNX, shrinks it
to int8 and writes the folder the backend reads (``STATEMENTS_SENTIMENT_MODEL_DIR``):

    model.onnx       int8 ONNX graph (runs on CPU with onnxruntime, no PyTorch)
    tokenizer.json   fast tokenizer
    sense.json       name, languages and label order

The deploy workflow runs this and bakes the folder into the backend image. By hand:

    pip install torch transformers onnx onnxscript onnxruntime==1.20.1
    python ml/export_sentiment.py --out models/sentiment-he

Default model: dicta-il/dictabert-sentiment (Hebrew; positive / negative / neutral),
licensed CC BY 4.0 by Dicta. Any 3-label sentiment model with a fast tokenizer works:
pass --model and --languages.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

# Sentences whose PyTorch scores are stored in sense.json: clear-cut ones, plus real headlines
# that a plain int8 build got badly wrong on CPUs without VNNI (they catch that again).
CHECK_TEXTS = [
    "נתניהו: זה יום נפלא לישראל",
    "תודה רבה לכל המתנדבים, אתם גיבורים אמיתיים",
    "לפיד: הממשלה הזאת היא אסון",
    "זו בושה וחרפה, הם שקרנים ופחדנים",
    "הישיבה תתקיים מחר בבוקר",
    "יאיר גולן מכחיש את ההקלות למחבלים בכלא",
    "פועל בכל הכוח להקים ממשלת אחדות עם ידידי לפיד",
    "״בנט נמצא בדרך אישית ופוליטית משמעותית״",
    "עשינו ויתורים לבנט ושקד, הם מסרבים לחתום",
    "\"צועד לממשלת שינוי\"",
]
CHECK_TOLERANCE = 0.35  # max difference in sentiment (p_pos - p_neg) from PyTorch


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="dicta-il/dictabert-sentiment")
    ap.add_argument("--name", default=None, help="short name stored with each statement (default: from --model)")
    ap.add_argument("--languages", default="he", help="comma-separated languages the model covers")
    ap.add_argument("--out", default="models/sentiment-he")
    ap.add_argument("--max-length", type=int, default=128)
    ap.add_argument("--no-quantize", action="store_true", help="keep float32 (4x bigger, slightly more exact)")
    args = ap.parse_args()

    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(args.model)
    if not tok.is_fast:
        raise SystemExit(f"{args.model} has no fast tokenizer (tokenizer.json); pick another model")
    model = AutoModelForSequenceClassification.from_pretrained(args.model).eval()
    id2label = {int(k): str(v).lower() for k, v in model.config.id2label.items()}
    labels = [id2label[i] for i in range(len(id2label))]
    if not {"negative", "positive"} <= set(labels):
        raise SystemExit(f"{args.model} labels are {labels}; need negative/positive (and neutral)")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sample = tok(["דוגמה קצרה", "another short example"], return_tensors="pt", padding=True)
    names = [n for n in ("input_ids", "attention_mask", "token_type_ids") if n in sample]
    dyn = {n: {0: "batch", 1: "seq"} for n in names}
    dyn["logits"] = {0: "batch"}

    with tempfile.TemporaryDirectory() as tmp:
        fp32 = Path(tmp) / "model.onnx"
        torch.onnx.export(
            model, tuple(sample[n] for n in names), str(fp32),
            input_names=names, output_names=["logits"], dynamic_axes=dyn, opset_version=17,
            dynamo=False,  # classic TorchScript exporter: a graph onnxruntime 1.20 can quantize
        )
        if args.no_quantize:
            shutil.copy(fp32, out / "model.onnx")
        else:
            # reduce_range (7-bit weights): on CPUs without VNNI (many servers) onnxruntime's
            # 8-bit matmul overflows and garbles the scores. per_channel keeps the accuracy.
            quantize_dynamic(
                str(fp32), str(out / "model.onnx"), weight_type=QuantType.QInt8,
                per_channel=True, reduce_range=True,
            )

    tok.backend_tokenizer.save(str(out / "tokenizer.json"))
    import numpy as np

    pos, neg = labels.index("positive"), labels.index("negative")
    with torch.no_grad():  # one sentence at a time: no padding effects
        probs = np.concatenate(
            [torch.softmax(model(**tok([t], return_tensors="pt")).logits, -1).numpy() for t in CHECK_TEXTS]
        )
    meta = {
        "name": args.name or args.model.split("/")[-1],
        "source": args.model,
        "languages": [x.strip() for x in args.languages.split(",") if x.strip()],
        "labels": labels,
        "max_length": args.max_length,
        "pad_id": tok.pad_token_id or 0,
        # The backend re-scores these when it loads the model and refuses a model that disagrees
        # with PyTorch (a broken build or a CPU that miscomputes it).
        "checks": [
            {"text": t, "label": labels[int(p.argmax())], "sentiment": round(float(p[pos] - p[neg]), 3)}
            for t, p in zip(CHECK_TEXTS, probs)
        ],
    }
    (out / "sense.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # Check: the ONNX model must agree with PyTorch on the check sentences.
    import onnxruntime as ort

    sess = ort.InferenceSession(str(out / "model.onnx"), providers=["CPUExecutionProvider"])
    logits = np.concatenate(
        [sess.run(None, {n: e[n].astype(np.int64) for n in names})[0] for e in (tok([t], return_tensors="np") for t in CHECK_TEXTS)]
    )
    onnx_probs = np.exp(logits - logits.max(1, keepdims=True))
    onnx_probs /= onnx_probs.sum(1, keepdims=True)
    bad = 0
    for t, p, q in zip(CHECK_TEXTS, onnx_probs, probs):
        a, b = float(p[pos] - p[neg]), float(q[pos] - q[neg])
        bad += labels[int(p.argmax())] != labels[int(q.argmax())] or abs(a - b) > CHECK_TOLERANCE
        print(f"{labels[int(p.argmax())]:8} {a:+.2f} (torch: {labels[int(q.argmax())]:8} {b:+.2f}) {t}")
    if bad:
        raise SystemExit(f"ONNX model disagrees with PyTorch on {bad} check sentence(s)")
    size = (out / "model.onnx").stat().st_size / 1e6
    print(f"wrote {out} ({size:.0f} MB model, labels {labels})")


if __name__ == "__main__":
    main()
