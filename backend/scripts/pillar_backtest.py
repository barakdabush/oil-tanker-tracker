"""Backtest every forecast feature (deep ensemble, 4-pillar, individual pillars) vs a random walk.

Replays ``build_forecast_replay`` (strictly leak-free per anchor date) across many historical
dates and scores each feature/horizon on MAE skill vs a 0% random walk, Diebold-Mariano p-value
(HAC for overlapping horizons), directional hit rate with a binomial p-value, Spearman IC, and
band coverage.

Usage (from ``backend/`` with DATABASE_URL set, e.g. inside the backend container):

    python -m scripts.pillar_backtest --days 365 --step 2 --symbols BZ=F CL=F \
        --out /tmp/pillar_backtest.json

Notes:
  * Only samples whose horizon has matured are scored; ``n`` per row shows the sample size.
  * Pillar-3/4 AIS snapshot features only exist since tracking began, so their ``n`` is smaller.
  * Deep-ensemble rows only cover dates with a logged ``deep_forecast_snapshots`` row.
  * Decision rule printed at the end: a feature earns the headline only if it beats the random
    walk (positive skill AND DM p < 0.05) at the 5d horizon.
  * ``--out`` writes the report the API validation gate reads (``FORECAST_GATE_REPORT_PATH``,
    default ``backend/data/forecast_gate_report.json``); see ``app/services/forecast_gate.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.database import async_session  # noqa: E402
from app.models.global_oil_features import OilPrice  # noqa: E402
from app.services import oil_price_predictor as opp  # noqa: E402
from app.services.forecast_backtest_metrics import Sample, score_forecasts  # noqa: E402

PRICE_COLUMN = {"BZ=F": "brent_close_usd", "CL=F": "wti_close_usd"}
TRADING_DAYS_PER_CALENDAR_DAY = 5.0 / 7.0


async def load_anchor_dates(symbol: str, days: int, step: int, latest_buffer_days: int) -> list[date]:
    column = getattr(OilPrice, PRICE_COLUMN[symbol])
    cutoff = date.today() - timedelta(days=days)
    last_usable = date.today() - timedelta(days=latest_buffer_days)
    async with async_session() as db:
        rows = (
            await db.execute(
                select(OilPrice.price_date)
                .where(OilPrice.price_date >= cutoff, OilPrice.price_date <= last_usable, column.is_not(None))
                .order_by(OilPrice.price_date.asc())
            )
        ).scalars().all()
    return list(rows)[::step]


def _to_return_pct(price: float, anchor_price: float) -> float:
    return (price / anchor_price - 1.0) * 100.0


async def collect_samples(
    symbols: list[str], days: int, step: int, max_dates: int | None
) -> dict[tuple[str, str, str], list[Sample]]:
    """Return samples keyed by (symbol, feature_key, horizon)."""
    samples: dict[tuple[str, str, str], list[Sample]] = defaultdict(list)
    for symbol in symbols:
        anchors = await load_anchor_dates(symbol, days, step, latest_buffer_days=3)
        if max_dates:
            anchors = anchors[-max_dates:]
        print(f"[{symbol}] replaying {len(anchors)} anchor dates", file=sys.stderr)
        for i, anchor in enumerate(anchors, 1):
            opp._REPLAY_CACHE.clear()
            async with async_session() as db:
                replay = await opp.build_forecast_replay(db, symbol=symbol, as_of_date=anchor, window_days=30)
            if replay.anchor_date != anchor or replay.anchor_price_usd <= 0:
                continue
            for feature in replay.features:
                if not feature.has_data:
                    continue
                for pt in feature.points:
                    if pt.actual_return_pct is None:
                        continue
                    samples[(symbol, feature.key, pt.horizon)].append(
                        Sample(
                            predicted_return_pct=pt.predicted_return_pct,
                            actual_return_pct=pt.actual_return_pct,
                            band_low_return_pct=_to_return_pct(pt.band_low_usd, replay.anchor_price_usd),
                            band_high_return_pct=_to_return_pct(pt.band_high_usd, replay.anchor_price_usd),
                        )
                    )
            if i % 25 == 0:
                print(f"  {symbol}: {i}/{len(anchors)}", file=sys.stderr)
    return samples


def hac_lag_for(horizon_label: str, step: int) -> int:
    horizon_calendar_days = int(horizon_label.rstrip("d"))
    horizon_trading_days = horizon_calendar_days * TRADING_DAYS_PER_CALENDAR_DAY
    return max(0, math.ceil(horizon_trading_days / step) - 1)


def build_report(samples: dict[tuple[str, str, str], list[Sample]], step: int) -> list[dict]:
    rows = []
    for (symbol, feature, horizon), pts in sorted(samples.items()):
        score = score_forecasts(pts, hac_lag=hac_lag_for(horizon, step))
        rows.append({"symbol": symbol, "feature": feature, "horizon": horizon, **score.to_dict()})
    return rows


def passes_gate(row: dict) -> bool:
    return (
        row["n"] >= 30
        and (row["mae_skill_vs_rw_pct"] or -1.0) > 0.0
        and row["dm_p_value"] is not None
        and row["dm_p_value"] < 0.05
    )


def print_table(rows: list[dict]) -> None:
    header = f"{'sym':<5} {'feature':<18} {'h':<3} {'n':>4} {'skill%':>7} {'DM p':>6} {'hit%':>6} {'hit p':>6} {'IC':>6} {'cov%':>5}  gate"
    print(header)
    print("-" * len(header))

    def fmt(v, spec):
        return format(v, spec) if v is not None else "  -"

    for r in rows:
        print(
            f"{r['symbol']:<5} {r['feature']:<18} {r['horizon']:<3} {r['n']:>4} "
            f"{fmt(r['mae_skill_vs_rw_pct'], '7.2f')} {fmt(r['dm_p_value'], '6.3f')} "
            f"{fmt(r['hit_rate_pct'], '6.1f')} {fmt(r['hit_p_value'], '6.3f')} "
            f"{fmt(r['spearman_ic'], '6.3f')} {fmt(r['band_coverage_pct'], '5.1f')}  "
            f"{'PASS' if passes_gate(r) else ''}"
        )
    print("\nHeadline decision (5d, must beat random walk, DM p<0.05, n>=30):")
    for symbol in sorted({r["symbol"] for r in rows}):
        winners = [r["feature"] for r in rows if r["symbol"] == symbol and r["horizon"] == "5d" and passes_gate(r)]
        print(f"  {symbol}: {', '.join(winners) if winners else 'NO feature beats the random walk'}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--symbols", nargs="+", default=["BZ=F", "CL=F"], choices=list(PRICE_COLUMN))
    parser.add_argument("--days", type=int, default=365, help="calendar look-back for anchor dates")
    parser.add_argument("--step", type=int, default=2, help="use every Nth price date as an anchor")
    parser.add_argument("--max-dates", type=int, default=None, help="cap anchors per symbol (most recent)")
    parser.add_argument("--out", type=Path, default=None, help="write the JSON report here")
    args = parser.parse_args()

    samples = await collect_samples(args.symbols, args.days, args.step, args.max_dates)
    rows = build_report(samples, args.step)
    print_table(rows)
    if args.out:
        args.out.write_text(json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(), "step": args.step, "days": args.days, "rows": rows}, indent=2))
        print(f"\nWrote {args.out}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
