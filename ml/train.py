"""Train the deep model under purged walk-forward CV, benchmark against baselines, write a leaderboard.

Examples
--------
    python -m ml.train --fast                       # 3 folds, 1 seed, small model (CPU smoke/benchmark)
    python -m ml.train --first-year 2016 --seeds 5  # full 11-fold run (use a GPU if available)
    python -m ml.train --final --seeds 5            # fit on all data and save weights for export

The device is auto-selected (``--device auto``): CUDA when available, otherwise CPU. No code changes
are needed when a GPU is added later.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from pathlib import Path

import numpy as np
import torch

from ml.baselines import default_baselines
from ml.config import HORIZONS, MEDIAN_IDX
from ml.cv import walk_forward_folds
from ml.data_sources import download_bars, load_bars_from_db, load_extras_from_db, load_extras_from_debug_api
from ml.dataset import Panel, build_panel
from ml.evaluate import apply_band_scale, dm_test, fit_band_scale, horizon_metrics, per_date_loss
from ml.tcn_model import DilatedTCNForecaster
from ml.tft_model import DeepOilForecaster, TFTConfig, multitask_loss

logger = logging.getLogger("ml.train")


def pick_device(name: str) -> torch.device:
    if name == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(name)


def _to_t(panel: Panel, rows: np.ndarray, device):
    x, m, a = panel.batch(rows)
    return (torch.from_numpy(x).to(device), torch.from_numpy(m).to(device), torch.from_numpy(a).to(device))


def _targets(panel: Panel, rows: np.ndarray, device):
    return (torch.from_numpy(panel.y_ret[rows]).to(device), torch.from_numpy(panel.y_rv[rows]).to(device),
            torch.from_numpy(panel.y_tb[rows]).to(device))


@torch.no_grad()
def predict_tft(model: DeepOilForecaster, panel: Panel, rows: np.ndarray, device, bs: int = 1024):
    model.eval()
    qs, rvs, tbs = [], [], []
    for i in range(0, len(rows), bs):
        r = rows[i : i + bs]
        q, rv, tb = model(*_to_t(panel, r, device))
        qs.append(q.float().cpu().numpy())
        rvs.append(rv.float().cpu().numpy())
        tbs.append(torch.softmax(tb.float(), -1).cpu().numpy())
    return np.concatenate(qs), np.concatenate(rvs), np.concatenate(tbs)


def fit_tft(panel: Panel, train_rows: np.ndarray, val_rows: np.ndarray, cfg: TFTConfig, seed: int,
            device, epochs: int, batch_size: int, lr: float, patience: int = 5,
            model_cls=DeepOilForecaster, ema_decay: float = 0.99):
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = model_cls(cfg).to(device)
    ema = {k: v.detach().clone() for k, v in model.state_dict().items()}
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=2e-2)
    steps_per_epoch = max(1, len(train_rows) // batch_size)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=epochs * steps_per_epoch, pct_start=0.15)
    use_amp = device.type == "cuda"
    best, best_state, bad = float("inf"), None, 0
    for ep in range(epochs):
        model.train()
        perm = rng.permutation(train_rows)
        t0, tot = time.time(), 0.0
        for s in range(steps_per_epoch):
            r = perm[s * batch_size : (s + 1) * batch_size]
            x, m, a = _to_t(panel, r, device)
            yr, yv, yt = _targets(panel, r, device)
            with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=use_amp):
                out = model(x, m, a)
            loss, _ = multitask_loss(tuple(o.float() for o in out), yr, yv, yt)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            tot += loss.item()
            with torch.no_grad():
                for k, v in model.state_dict().items():
                    if v.is_floating_point():
                        ema[k].mul_(ema_decay).add_(v.detach(), alpha=1.0 - ema_decay)
                    else:
                        ema[k].copy_(v)
        # validate on EMA weights
        raw_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        model.load_state_dict(ema)
        model.eval()
        with torch.no_grad():
            vl, vn = 0.0, 0
            for i in range(0, len(val_rows), 1024):
                r = val_rows[i : i + 1024]
                yr, yv, yt = _targets(panel, r, device)
                l, _ = multitask_loss(model(*_to_t(panel, r, device)), yr, yv, yt)
                vl += l.item() * len(r)
                vn += len(r)
            vl /= max(vn, 1)
        logger.info("  ep %02d train %.4f val_ema %.4f (%.1fs)", ep + 1, tot / steps_per_epoch, vl, time.time() - t0)
        if vl < best - 1e-4:
            best, bad = vl, 0
            best_state = {k: v.detach().clone() for k, v in ema.items()}
        else:
            bad += 1
        model.load_state_dict(raw_state)
        if bad >= patience:
            break
    if best_state is not None:
        model.load_state_dict(best_state)
    return model


def build_data(args) -> Panel:
    extras = None
    if args.db_dsn:
        try:
            bars = load_bars_from_db(args.db_dsn)
        except Exception as exc:
            logger.warning("load_bars_from_db failed (%s); falling back to Yahoo bars", exc)
            bars = {}
        if not bars:
            bars = download_bars(range_str="max")
        extras = load_extras_from_db(args.db_dsn)
        logger.info("loaded bars+extras from DB (extras: %s)", list(extras))
    else:
        bars = download_bars(range_str="max")
        if args.debug_url and args.debug_token:
            extras = load_extras_from_debug_api(args.debug_url, args.debug_token)
            logger.info("loaded extras from debug API (extras: %s)", list(extras))
    return build_panel(bars, extras=extras, lookback=args.lookback)


def make_cfg(panel: Panel, args) -> TFTConfig:
    return TFTConfig(n_channels=panel.n_channels, n_assets=len(panel.assets), n_horizons=len(panel.horizons),
                     d_model=args.d_model, n_layers=args.layers, dropout=args.dropout)


def run_leaderboard(args) -> dict:
    device = pick_device(args.device)
    torch.set_num_threads(os.cpu_count() or 1)
    logger.info("device=%s", device)
    panel = build_data(args)
    L = panel.labeled_rows
    folds = walk_forward_folds(panel.date[L], args.first_year, args.last_year)
    if args.fast:
        folds = [f for f in folds if f.test_year in (2020, 2023, 2025)] or folds[-3:]
    cfg = make_cfg(panel, args)
    logger.info("panel rows=%d labeled=%d channels=%d folds=%s", len(panel.X), len(L), panel.n_channels,
                [f.test_year for f in folds])

    use_tcn = not args.no_tcn
    primary = "ens" if use_tcn else "tft"
    deep_names = ["tft", "tcn", "ens"] if use_tcn else ["tft", "tft_cal"]
    names = [b.name for b in default_baselines(not args.no_lgbm)] + deep_names
    store = {n: {"q": [], "rv": []} for n in names}
    y_all, rv_all, dates_all, fold_all = [], [], [], []
    per_fold: list[dict] = []
    for f in folds:
        tr, va, te = L[f.train_mask], L[f.val_mask], L[f.test_mask]
        logger.info("=== fold test_year=%d train=%d val=%d test=%d", f.test_year, len(tr), len(va), len(te))
        fold_preds: dict[str, tuple] = {}
        for b in default_baselines(not args.no_lgbm):
            t0 = time.time()
            b.fit(panel, np.concatenate([tr, va]))
            fold_preds[b.name] = b.predict(panel, te)
            logger.info("  baseline %-14s fit+predict %.1fs", b.name, time.time() - t0)
        seed_q, seed_rv, seed_vq = [], [], []
        for s in range(args.seeds):
            t0 = time.time()
            m = fit_tft(panel, tr, va, cfg, seed=s, device=device, epochs=args.epochs,
                        batch_size=args.batch_size, lr=args.lr, model_cls=DeepOilForecaster)
            q, rv, _ = predict_tft(m, panel, te, device)
            seed_q.append(q); seed_rv.append(rv)
            if not use_tcn:
                seed_vq.append(predict_tft(m, panel, va, device)[0])
            logger.info("  tft seed %d done in %.1fs", s, time.time() - t0)
        fold_preds["tft"] = (np.mean(seed_q, 0), np.mean(seed_rv, 0))
        if use_tcn:
            tcn_q, tcn_rv = [], []
            for s in range(args.seeds):
                t0 = time.time()
                m = fit_tft(panel, tr, va, cfg, seed=100 + s, device=device, epochs=args.epochs,
                            batch_size=args.batch_size, lr=args.lr, model_cls=DilatedTCNForecaster)
                q, rv, _ = predict_tft(m, panel, te, device)
                tcn_q.append(q); tcn_rv.append(rv)
                logger.info("  tcn seed %d done in %.1fs", s, time.time() - t0)
            fold_preds["tcn"] = (np.mean(tcn_q, 0), np.mean(tcn_rv, 0))
            fold_preds["ens"] = (
                0.5 * (fold_preds["tft"][0] + fold_preds["tcn"][0]),
                0.5 * (fold_preds["tft"][1] + fold_preds["tcn"][1]),
            )
        else:
            scales = fit_band_scale(np.mean(seed_vq, 0), panel.y_ret[va])
            fold_preds["tft_cal"] = (apply_band_scale(fold_preds["tft"][0], scales), fold_preds["tft"][1])
        y, yrv = panel.y_ret[te], panel.y_rv[te]
        row = {"test_year": f.test_year, "n_test": int(len(te))}
        for n in names:
            q, rv = fold_preds[n]
            store[n]["q"].append(q)
            store[n]["rv"].append(rv)
            mm = horizon_metrics(q, y, rv, yrv, panel.horizons)
            row[n] = {h: mm[h]["crps"] for h in mm}
        per_fold.append(row)
        y_all.append(y); rv_all.append(yrv); dates_all.append(panel.date[te]); fold_all.append(np.full(len(te), f.test_year))
        logger.info("  fold CRPS h5: %s", {n: round(row[n]["h5"], 4) for n in names})

    y, yrv, dates = np.concatenate(y_all), np.concatenate(rv_all), np.concatenate(dates_all)
    result: dict = {"config": cfg.to_dict(), "device": str(device), "primary": primary,
                    "folds": [f.test_year for f in folds], "horizons": list(panel.horizons),
                    "pooled": {}, "per_fold_crps": per_fold, "dm_vs_tft": {}}
    for n in names:
        q, rv = np.concatenate(store[n]["q"]), np.concatenate(store[n]["rv"])
        store[n]["Q"], store[n]["RV"] = q, rv
        result["pooled"][n] = horizon_metrics(q, y, rv, yrv, panel.horizons)
    for j, h in enumerate(panel.horizons):
        lt = per_date_loss(store[primary]["Q"], y, dates, j)
        for n in names:
            if n == primary:
                continue
            ln = per_date_loss(store[n]["Q"], y, dates, j)
            stat, p = dm_test(ln.to_numpy(), lt.reindex(ln.index).to_numpy(), h)
            result["dm_vs_tft"].setdefault(n, {})[f"h{h}"] = {"stat": stat, "p": p}
    result["wins_by_fold_h5"] = {
        n: int(sum(1 for r in per_fold if r[primary]["h5"] < r[n]["h5"])) for n in names if n != primary
    }
    out = Path(args.out or f"ml/runs/{time.strftime('%Y%m%d_%H%M%S')}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "leaderboard.json").write_text(json.dumps(result, indent=2))
    (out / "leaderboard.md").write_text(render_md(result, names))
    logger.info("wrote %s", out)
    print(render_md(result, names))
    return result


def render_md(res: dict, names: list[str]) -> str:
    prim = res.get("primary", "tft")
    lines = [f"# Leaderboard (device={res['device']}, primary={prim}, folds={res['folds']})", ""]
    for h in res["horizons"]:
        key = f"h{h}"
        lines += [f"## Horizon {h}d (pooled out-of-sample)", "",
                  f"| model | CRPS | cov70 | hit | hit top20% | rankIC | QLIKE | DM p vs {prim} |",
                  "|---|---|---|---|---|---|---|---|"]
        for n in sorted(names, key=lambda n: res["pooled"][n][key]["crps"]):
            m = res["pooled"][n][key]
            dm = res["dm_vs_tft"].get(n, {}).get(key, {})
            dmp = "-" if not dm else f"{dm['p']:.3f} ({prim} {'better' if dm['stat'] > 0 else 'worse'})"
            lines.append(f"| {n} | {m['crps']:.4f} | {m['coverage70']:.3f} | {m['hit_rate']:.3f} | "
                         f"{m['hit_rate_top20_conviction']:.3f} | {m['rank_ic']:.3f} | {m['qlike']:.3f} | {dmp} |")
        lines.append("")
    lines += [f"## {prim.upper()} fold wins at h5 (lower CRPS)", "", json.dumps(res["wins_by_fold_h5"]), ""]
    return "\n".join(lines)


def run_final(args) -> None:
    """Fit seeds on all labeled data (last 252 dates = validation) and save weights for ONNX export."""
    device = pick_device(args.device)
    panel = build_data(args)
    L = panel.labeled_rows
    uniq = np.unique(panel.date[L])
    val_start = uniq[-252]
    emb = 10
    cut = uniq[-252 - emb]
    tr = L[panel.date[L] <= cut]
    va = L[panel.date[L] >= val_start]
    cfg = make_cfg(panel, args)
    out = Path(args.out or "ml/runs/final")
    out.mkdir(parents=True, exist_ok=True)
    archs = [("tft", DeepOilForecaster, 0)] + ([] if args.no_tcn else [("tcn", DilatedTCNForecaster, 100)])
    val_qs = []
    for arch, cls, offset in archs:
        for s in range(args.seeds):
            m = fit_tft(panel, tr, va, cfg, seed=offset + s, device=device, epochs=args.epochs,
                        batch_size=args.batch_size, lr=args.lr, model_cls=cls)
            vq, _, _ = predict_tft(m, panel, va, device)
            val_qs.append(vq)
            torch.save({"arch": arch, "state": m.state_dict(), "cfg": cfg.to_dict(), "channels": panel.channels,
                        "assets": list(panel.assets), "horizons": list(panel.horizons),
                        "lookback": panel.lookback, "data_cutoff": str(uniq[-1])}, out / f"{arch}_seed{s}.pt")
            logger.info("saved %s seed %d", arch, s)
    if val_qs:
        scales = fit_band_scale(np.mean(val_qs, axis=0), panel.y_ret[va]).tolist()
        (out / "band_scales.json").write_text(json.dumps({"band_scales": [round(float(x), 4) for x in scales]}, indent=2))
        logger.info("saved conformal band_scales: %s", [round(float(x), 3) for x in scales])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="3 folds, small/quick settings")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--first-year", type=int, default=2016)
    ap.add_argument("--last-year", type=int, default=2026)
    ap.add_argument("--seeds", type=int, default=None)
    ap.add_argument("--epochs", type=int, default=None)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--d-model", type=int, default=None)
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--dropout", type=float, default=0.2)
    ap.add_argument("--lookback", type=int, default=120)
    ap.add_argument("--no-lgbm", action="store_true")
    ap.add_argument("--no-tcn", action="store_true")
    ap.add_argument("--db-dsn", default=os.environ.get("ML_DB_DSN"))
    ap.add_argument("--debug-url", default=os.environ.get("ML_DEBUG_URL"))
    ap.add_argument("--debug-token", default=os.environ.get("ADMIN_DEBUG_TOKEN"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.fast:
        args.seeds = args.seeds or 1
        args.epochs = args.epochs or 8
        args.d_model = args.d_model or 48
    else:
        args.seeds = args.seeds or 5
        args.epochs = args.epochs or 20
        args.d_model = args.d_model or 128
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run_final(args) if args.final else run_leaderboard(args)


if __name__ == "__main__":
    main()
