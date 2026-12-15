"""Event study, end to start: what did the news look like before Brent spike days vs ordinary days?

Spike day T: |close-to-close log return on T| / sigma_{T-1} >= ``--z`` (EWMA sigma, so "big for the
regime", not big in dollars). Ordinary days: everything else with enough history.

Historical news timestamps only carry a calendar date (backfill stamps 07:00/08:00 UTC), so windows
are calendar-date based and labelled honestly:

  same   news dated T                      -> reaction/explanation, NOT usable for prediction
  prev   news dated the previous trading day -> ambiguous (may be after that day's close)
  pre    news dated T-5 .. T-2 (calendar days) -> strictly before, usable for prediction

Per window we measure volume (events, articles, sources) normalised by the trailing 60-day average
(news volume grew ~15x over the history, so raw counts are not comparable), severity, novelty,
category shares, and embedding topic shift (1 - cosine between the window's mean embedding and the
previous 30 days' mean). Spike vs ordinary differences are tested with a permutation test and AUC.
An out-of-sample logistic test checks whether the window's mean embedding separates spikes.

    python -m ml.news_spike_study --base-url https://<host> [--z 2.5] [--show 12]
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from ml.labels import ewma_sigma, log_returns
from ml.news_analogs import CACHE_DIR, fetch_debug_api, load_bars_from_api, load_events_from_api

CATS = (
    "geopolitical_escalation", "sanctions_enforcement", "chokepoint_attack_blockade",
    "opec_production_decision", "oil_majors_noc_guidance", "inventory_macro_surprise",
    "refinery_pipeline_outage", "rerouting_freight_surge", "us_policy_tariffs_trump",
)


def load_event_meta(base_url: str, token: str = "proxy-injected") -> pd.DataFrame:
    path = CACHE_DIR / "news_events_meta.parquet"
    if path.exists():
        return pd.read_parquet(path)
    df = fetch_debug_api(
        base_url,
        "SELECT id, first_seen_at, headline, event_type, article_count, distinct_sources, "
        "max_source_tier, rule_severity, novelty_score FROM news_events ORDER BY id",
        token,
    )
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def daily_news(meta: pd.DataFrame, emb_by_id: dict[int, np.ndarray]) -> tuple[pd.DataFrame, dict]:
    """Per calendar day aggregates + per day (sum of source-weighted embeddings, weight)."""
    m = meta.copy()
    m["d"] = pd.to_datetime(m["first_seen_at"], utc=True, format="ISO8601").dt.tz_convert(None).dt.normalize()
    for c in ("article_count", "distinct_sources", "rule_severity", "novelty_score", "max_source_tier"):
        m[c] = pd.to_numeric(m[c], errors="coerce")
    g = m.groupby("d")
    day = pd.DataFrame({
        "events": g.size(),
        "articles": g["article_count"].sum(),
        "sources": g["distinct_sources"].sum(),
        "sev_max": g["rule_severity"].max(),
        "sev_mean": g["rule_severity"].mean(),
        "novelty": g["novelty_score"].mean(),
    })
    for c in CATS:
        day[f"n_{c}"] = g["event_type"].apply(lambda s, c=c: (s == c).sum())
    full = pd.date_range(day.index.min(), day.index.max(), freq="D")
    day = day.reindex(full)
    cnt_cols = ["events", "articles", "sources", *[f"n_{c}" for c in CATS]]
    day[cnt_cols] = day[cnt_cols].fillna(0.0)
    emb_day: dict = {}
    for d, grp in m.groupby("d"):
        vecs = [(emb_by_id[i], max(float(s or 1), 1.0)) for i, s in zip(grp["id"], grp["distinct_sources"])
                if i in emb_by_id]
        if vecs:
            emb_day[d] = (sum(v * w for v, w in vecs), sum(w for _, w in vecs))
    return day, emb_day


def _cos(a, b):
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(a @ b / (na * nb)) if na > 0 and nb > 0 else np.nan


def window_features(day: pd.DataFrame, emb_day: dict, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """Aggregate calendar days [start, end] and compare with the 60 days before ``start``."""
    w = day.loc[start:end]
    base = day.loc[start - pd.Timedelta(days=60): start - pd.Timedelta(days=1)]
    ndays = max(len(w), 1)
    f = {}
    for c in ("events", "articles", "sources"):
        b = base[c].mean()
        f[f"{c}_ratio"] = (w[c].sum() / ndays) / b if b and b > 0 else np.nan
    f["active_days_share"] = float((w["events"] > 0).mean()) if len(w) else np.nan
    f["sev_max"] = w["sev_max"].max()
    f["sev_mean"] = w["sev_mean"].mean()
    f["novelty"] = w["novelty"].mean()
    tot = w["events"].sum()
    for c in CATS:
        bshare = base[f"n_{c}"].sum() / max(base["events"].sum(), 1)
        f[f"share_{c}"] = (w[f"n_{c}"].sum() / tot - bshare) if tot > 0 else np.nan
    cur = [emb_day[d] for d in pd.date_range(start, end) if d in emb_day]
    prev = [emb_day[d] for d in pd.date_range(start - pd.Timedelta(days=30), start - pd.Timedelta(days=1))
            if d in emb_day]
    if cur and prev:
        vc = sum(v for v, _ in cur) / sum(w_ for _, w_ in cur)
        vp = sum(v for v, _ in prev) / sum(w_ for _, w_ in prev)
        f["topic_shift"] = 1.0 - _cos(vc, vp)
        f["_emb"] = vc
    else:
        f["topic_shift"] = np.nan
        f["_emb"] = None
    return f


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    pos, neg = pos[np.isfinite(pos)], neg[np.isfinite(neg)]
    if not len(pos) or not len(neg):
        return np.nan
    r = pd.Series(np.r_[pos, neg]).rank().to_numpy()
    return float((r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def perm_p(pos: np.ndarray, neg: np.ndarray, n: int = 4000, seed: int = 0) -> float:
    pos, neg = pos[np.isfinite(pos)], neg[np.isfinite(neg)]
    if len(pos) < 5 or len(neg) < 5:
        return np.nan
    allv = np.r_[pos, neg]
    obs = abs(np.median(pos) - np.median(neg))
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(n):
        rng.shuffle(allv)
        hits += abs(np.median(allv[: len(pos)]) - np.median(allv[len(pos):])) >= obs
    return (hits + 1) / (n + 1)


def build_table(bars: pd.DataFrame, day: pd.DataFrame, emb_day: dict, zthr: float) -> pd.DataFrame:
    r = log_returns(bars["close"])
    sig = ewma_sigma(r).shift(1)
    z = (r / sig).dropna()
    first = day.index.min() + pd.Timedelta(days=75)
    dates = z.index[z.index >= first]
    rows = []
    trading = bars.index
    for T in dates:
        pos = trading.get_loc(T)
        prev = trading[pos - 1]
        row = {"date": T, "z": float(z.loc[T]), "ret_pct": 100 * float(r.loc[T]), "spike": abs(z.loc[T]) >= zthr}
        for name, (s, e) in {
            "same": (T, T),
            "prev": (prev, prev),
            "pre": (T - pd.Timedelta(days=5), prev - pd.Timedelta(days=1)),
        }.items():
            if e < s:
                continue
            for k, v in window_features(day, emb_day, s, e).items():
                row[f"{name}:{k}"] = v
        rows.append(row)
    return pd.DataFrame(rows).set_index("date")


def compare(tab: pd.DataFrame) -> pd.DataFrame:
    sp, rg = tab[tab.spike], tab[~tab.spike]
    out = []
    for c in tab.columns:
        if ":" not in c or c.endswith("_emb"):
            continue
        a, b = sp[c].astype(float).to_numpy(), rg[c].astype(float).to_numpy()
        out.append({
            "window": c.split(":")[0], "feature": c.split(":")[1],
            "spike_median": np.nanmedian(a), "regular_median": np.nanmedian(b),
            "auc": auc(a, b), "perm_p": perm_p(a, b),
        })
    return pd.DataFrame(out)


def embedding_oos_auc(tab: pd.DataFrame, window: str, n_comp: int = 10) -> float:
    """Expanding yearly split: PCA + logistic on the window's mean embedding, scored on later years."""
    from sklearn.decomposition import PCA
    from sklearn.linear_model import LogisticRegression

    col = f"{window}:_emb"
    t = tab[tab[col].notna()]
    X = np.stack(t[col].to_numpy())
    y = t["spike"].to_numpy().astype(int)
    years = t.index.year
    scores, truth = [], []
    for yr in sorted(set(years))[1:]:
        tr, te = years < yr, years == yr
        if y[tr].sum() < 10 or y[te].sum() == 0:
            continue
        pca = PCA(n_components=n_comp).fit(X[tr])
        clf = LogisticRegression(C=0.5, class_weight="balanced", max_iter=2000).fit(pca.transform(X[tr]), y[tr])
        scores.append(clf.predict_proba(pca.transform(X[te]))[:, 1])
        truth.append(y[te])
    if not scores:
        return np.nan
    s, yt = np.concatenate(scores), np.concatenate(truth)
    return auc(s[yt == 1], s[yt == 0])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--symbol", default="BZ=F")
    ap.add_argument("--z", type=float, default=2.5)
    ap.add_argument("--show", type=int, default=12)
    args = ap.parse_args()

    meta = load_event_meta(args.base_url)
    raw = load_events_from_api(args.base_url)
    emb_by_id = {int(i): np.asarray(e, dtype=np.float32) for i, e in zip(raw["id"], raw["embedding"])}
    bars = load_bars_from_api(args.base_url, ("BZ=F", "CL=F"))[args.symbol]
    day, emb_day = daily_news(meta, emb_by_id)
    tab = build_table(bars, day, emb_day, args.z)
    print(f"{args.symbol}: {len(tab)} days {tab.index.min().date()}..{tab.index.max().date()}, "
          f"spikes |z|>={args.z}: {int(tab.spike.sum())} (up {int((tab.spike & (tab.z > 0)).sum())}, "
          f"down {int((tab.spike & (tab.z < 0)).sum())})")
    res = compare(tab)
    pd.set_option("display.width", 200)
    for w in ("same", "prev", "pre"):
        r = res[res.window == w].sort_values("perm_p")
        print(f"\n== window: {w} ==")
        print(r.round(3).to_string(index=False))
        print(f"embedding classifier out-of-sample AUC ({w}): {embedding_oos_auc(tab, w):.3f}")

    meta = meta.copy()
    meta["d"] = pd.to_datetime(meta["first_seen_at"], utc=True, format="ISO8601").dt.tz_convert(None).dt.normalize()
    meta["distinct_sources"] = pd.to_numeric(meta["distinct_sources"], errors="coerce").fillna(1)
    top = tab[tab.spike].reindex(tab[tab.spike].z.abs().sort_values(ascending=False).index).head(args.show)
    print("\n== biggest spikes and their news ==")
    for T, row in top.iterrows():
        pos = bars.index.get_loc(T)
        prev = bars.index[pos - 1]
        print(f"\n{T.date()}  move {row.ret_pct:+.1f}%  (z={row.z:+.1f})")
        for label, s, e in (("same", T, T), ("prev", prev, prev),
                            ("pre ", T - pd.Timedelta(days=5), prev - pd.Timedelta(days=1))):
            sel = meta[(meta.d >= s) & (meta.d <= e)].sort_values("distinct_sources", ascending=False).head(3)
            for _, n in sel.iterrows():
                print(f"   {label} {n.d.date()} [{n.event_type}] {str(n.headline)[:110]}")


if __name__ == "__main__":
    main()
