"""News analog features from dense event embeddings (zero look-ahead).

Idea: when an important event appears, find the most similar *past* events (cosine similarity of
their embeddings) and summarise what prices did after them. 512 embedding dimensions become a few
stationary daily numbers:

  * ``an_ret_{h}``  similarity-weighted mean vol-normalised forward return after the analogs,
                    minus the pool's average (so it is an *excess* expectation)
  * ``an_rv_{h}``   the same for the forward log realised-variance ratio (expected turbulence)
  * ``an_sim``      mean similarity of the analogs used (how confident the match is)
  * ``an_on``       1 when at least one important event was in the window, else 0

Timing rules (all causal):
  * an event first seen on calendar day ``d`` enters at the first trading row strictly after ``d``
    (same convention as the Feldman channels in ``ml.dataset``), called its *entry row* ``t_e``;
  * its outcome is the label at its entry row (returns over ``t_e+1 .. t_e+h``);
  * at feature row ``t`` an analog ``p`` may be used only if its outcome was known by the close of
    ``t``: ``t_p + h <= t``.

A category-only control (``cat_ret_{h}``, ``cat_rv_{h}``) uses the same pool and timing but matches
on ``event_type`` instead of embeddings, so the evaluation can tell whether embeddings add anything
beyond the existing categories.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ml.labels import make_labels

CACHE_DIR = Path(__file__).resolve().parent / "data"


@dataclass(frozen=True)
class AnalogConfig:
    horizons: tuple[int, ...] = (1, 3, 5)
    window_rows: int = 3          # events entering in the last N trading rows are "today's news"
    top_events: int = 5           # most severe events used per day (keeps history and live comparable)
    k: int = 30                   # analogs per event
    min_sim: float = 0.55         # cosine floor for an analog to count
    min_pool: int = 150           # no feature until this many past events have known outcomes
    shrink: float = 10.0          # Bayesian shrinkage of analog means toward the pool mean


# ----------------------------------------------------------------------------- loading


def fetch_debug_api(base_url: str, sql: str, token: str = "proxy-injected", page: int = 500) -> pd.DataFrame:
    """Page a read-only query through ``/api/debug/query`` (``sql`` must end with ``ORDER BY`` a unique key)."""
    import httpx

    url = base_url.rstrip("/") + "/api/debug/query"
    rows: list[dict] = []
    offset = 0
    with httpx.Client(timeout=120.0) as client:
        while True:
            r = client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"sql": f"{sql} LIMIT {page} OFFSET {offset}", "limit": page},
            )
            r.raise_for_status()
            batch = r.json().get("rows", [])
            rows.extend(batch)
            if len(batch) < page:
                break
            offset += page
    return pd.DataFrame(rows)


def load_events_from_api(base_url: str, token: str = "proxy-injected", cache: bool = True) -> pd.DataFrame:
    path = CACHE_DIR / "news_events_emb.parquet"
    if cache and path.exists():
        return pd.read_parquet(path)
    df = fetch_debug_api(
        base_url,
        "SELECT id, first_seen_at, event_type, rule_severity, distinct_sources, embedding "
        "FROM news_events WHERE jsonb_typeof(embedding) = 'array' ORDER BY id",
        token,
    )
    if cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, index=False)
    return df


def load_bars_from_api(base_url: str, symbols: tuple[str, ...], token: str = "proxy-injected",
                       cache: bool = True) -> dict[str, pd.DataFrame]:
    path = CACHE_DIR / "bars_api.parquet"
    if cache and path.exists():
        df = pd.read_parquet(path)
    else:
        sym_sql = ",".join(f"'{s}'" for s in symbols)
        df = fetch_debug_api(
            base_url,
            "SELECT symbol, bar_date, open, high, low, close, volume FROM market_bars_daily "
            f"WHERE symbol IN ({sym_sql}) ORDER BY symbol, bar_date",
            token,
        )
        if cache:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            df.to_parquet(path, index=False)
    df["bar_date"] = pd.to_datetime(df["bar_date"])
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return {
        s: g.set_index("bar_date").drop(columns="symbol").rename_axis("date").sort_index()
        for s, g in df.groupby("symbol")
    }


def prepare_events(raw: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
    """Return (events frame, L2-normalised embedding matrix) sorted by first_seen_at."""
    ev = raw.copy()
    ev["first_seen_at"] = pd.to_datetime(ev["first_seen_at"], utc=True, format="ISO8601")
    ev = ev.sort_values(["first_seen_at", "id"]).reset_index(drop=True)
    emb = np.stack([np.asarray(e, dtype=np.float32) for e in ev["embedding"]])
    emb /= np.linalg.norm(emb, axis=1, keepdims=True).clip(min=1e-8)
    sev = pd.to_numeric(ev.get("rule_severity"), errors="coerce").fillna(0.0)
    src = pd.to_numeric(ev.get("distinct_sources"), errors="coerce").fillna(1.0).clip(lower=1.0)
    # importance: severity, then breadth of coverage (log so a 40-source story does not dominate)
    ev["importance"] = sev + 0.1 * np.log1p(src)
    return ev.drop(columns=["embedding"]), emb


# ----------------------------------------------------------------------------- features


def entry_rows(event_times: pd.Series, trading_dates: pd.DatetimeIndex) -> np.ndarray:
    """Index of the first trading date strictly after each event's calendar day (len(dates) if none)."""
    days = pd.to_datetime(event_times, utc=True, format="ISO8601").dt.tz_convert(None).dt.normalize().to_numpy("datetime64[D]")
    td = trading_dates.to_numpy("datetime64[D]")
    return np.searchsorted(td, days, side="right")


def build_analog_features(
    ev: pd.DataFrame,
    emb: np.ndarray,
    bars: pd.DataFrame,
    cfg: AnalogConfig = AnalogConfig(),
) -> pd.DataFrame:
    """Daily analog features for one asset (indexed by its trading dates)."""
    idx = bars.index
    n = len(idx)
    labels = make_labels(bars, cfg.horizons)
    t_e = entry_rows(ev["first_seen_at"], idx)
    valid = t_e < n
    ev, emb, t_e = ev.loc[valid].reset_index(drop=True), emb[valid], t_e[valid]
    types = ev["event_type"].fillna("other").to_numpy()
    imp = ev["importance"].to_numpy(float)

    out = {"an_sim": np.full(n, np.nan), "an_on": np.full(n, np.nan)}
    outcomes = {}
    for h in cfg.horizons:
        out[f"an_ret_{h}"] = np.full(n, np.nan)
        out[f"an_rv_{h}"] = np.full(n, np.nan)
        out[f"cat_ret_{h}"] = np.full(n, np.nan)
        out[f"cat_rv_{h}"] = np.full(n, np.nan)
        outcomes[h] = (
            labels[f"ret_z_{h}"].to_numpy(float)[t_e].clip(-5, 5),
            labels[f"lrv_{h}"].to_numpy(float)[t_e].clip(-5, 5),
        )

    order = np.argsort(t_e, kind="stable")
    t_sorted = t_e[order]
    for t in range(n):
        # today's news: events entering in rows (t - window + 1) .. t
        lo = np.searchsorted(t_sorted, t - cfg.window_rows + 1, side="left")
        hi = np.searchsorted(t_sorted, t, side="right")
        today = order[lo:hi]
        hmax = max(cfg.horizons)
        pool_known_max = np.searchsorted(t_sorted, t - hmax, side="right")
        if pool_known_max < cfg.min_pool:
            continue
        if len(today) == 0:
            out["an_on"][t] = 0.0
            out["an_sim"][t] = 0.0
            for h in cfg.horizons:
                for k in (f"an_ret_{h}", f"an_rv_{h}", f"cat_ret_{h}", f"cat_rv_{h}"):
                    out[k][t] = 0.0
            continue
        today = today[np.argsort(-imp[today], kind="stable")[: cfg.top_events]]
        out["an_on"][t] = 1.0
        sims_used = []
        for h in cfg.horizons:
            known = order[: np.searchsorted(t_sorted, t - h, side="right")]
            known = known[np.isfinite(outcomes[h][0][known]) & np.isfinite(outcomes[h][1][known])]
            if len(known) < cfg.min_pool:
                continue  # leave NaN: too few analogs with known outcomes for this horizon
            r_all, v_all = outcomes[h][0][known], outcomes[h][1][known]
            mu_r, mu_v = r_all.mean(), v_all.mean()
            sim = emb[today] @ emb[known].T                                    # (E, P)
            an_r, an_v, cat_r, cat_v, w_ev = [], [], [], [], []
            for i, e in enumerate(today):
                s = sim[i]
                top = np.argpartition(-s, min(cfg.k, len(s) - 1))[: cfg.k]
                top = top[s[top] >= cfg.min_sim]
                if len(top):
                    w = s[top] - cfg.min_sim + 1e-3
                    neff = w.sum() / w.max()
                    lam = neff / (neff + cfg.shrink)
                    an_r.append(lam * (np.average(r_all[top], weights=w) - mu_r))
                    an_v.append(lam * (np.average(v_all[top], weights=w) - mu_v))
                    if h == cfg.horizons[0]:
                        sims_used.append(float(s[top].mean()))
                else:
                    an_r.append(0.0)
                    an_v.append(0.0)
                same = types[known] == types[e]
                ns = int(same.sum())
                lam_c = ns / (ns + cfg.shrink)
                cat_r.append(lam_c * (r_all[same].mean() - mu_r) if ns else 0.0)
                cat_v.append(lam_c * (v_all[same].mean() - mu_v) if ns else 0.0)
                w_ev.append(max(imp[e], 1e-3))
            w_ev = np.asarray(w_ev)
            out[f"an_ret_{h}"][t] = np.average(an_r, weights=w_ev)
            out[f"an_rv_{h}"][t] = np.average(an_v, weights=w_ev)
            out[f"cat_ret_{h}"][t] = np.average(cat_r, weights=w_ev)
            out[f"cat_rv_{h}"][t] = np.average(cat_v, weights=w_ev)
        out["an_sim"][t] = float(np.mean(sims_used)) if sims_used else 0.0
    return pd.DataFrame(out, index=idx)


def first_feature_date(feats: pd.DataFrame) -> Optional[pd.Timestamp]:
    ok = feats["an_on"].notna()
    return feats.index[ok.argmax()] if ok.any() else None
