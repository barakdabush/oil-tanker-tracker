"""Backfill historical port_daily_stats from stored positions and rebuild the data-coverage ledger.

Run from ``backend/`` (DATABASE_URL set, e.g. inside the backend container):

    python -m scripts.backfill_port_daily_stats --dry-run                    # what would be written
    python -m scripts.backfill_port_daily_stats --from 2026-03-25            # real run, to yesterday
    python -m scripts.backfill_port_daily_stats --coverage-only              # only (re)build the ledger

Live rows are never overwritten; blind days (no positions) are skipped and recorded in
``data_coverage_daily``. Backfilled rows carry ``data_source='backfill'``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.services.data_coverage import refresh_coverage  # noqa: E402
from app.services.port_stats_backfill import backfill_range  # noqa: E402


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2026, 3, 25))
    p.add_argument("--to", dest="end", type=date.fromisoformat, default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--overwrite-backfill", action="store_true", help="recompute rows already tagged backfill")
    p.add_argument("--coverage-only", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    end = a.end or (datetime.now(timezone.utc).date() - timedelta(days=1))

    if a.coverage_only:
        rows = await refresh_coverage(a.start, end)
        by = {}
        for r in rows:
            by[r["status"]] = by.get(r["status"], 0) + 1
        print(json.dumps(by))
        return
    res = await backfill_range(a.start, end, dry_run=a.dry_run, overwrite_backfill=a.overwrite_backfill)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
