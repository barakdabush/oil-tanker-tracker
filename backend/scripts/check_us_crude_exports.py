"""Compare the crude we saw loaded at US ports with the official exports of the EIA. Reads only, writes nothing.

Run where the database is, with the code of this version on PYTHONPATH:
    python scripts/check_us_crude_exports.py
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
from sqlalchemy import text

from app.database import async_session
from app.services.oil_fundamentals_fetcher import EIA_SERIES_MAP, OilFundamentalsFetcher
from app.services.us_crude_exports import WEEKS, load_crude_export_check


async def main() -> None:
    first_week = date.today() - timedelta(weeks=WEEKS + 1)
    async with httpx.AsyncClient(timeout=30.0) as client:
        official = await OilFundamentalsFetcher()._fetch_eia_series(client, EIA_SERIES_MAP["eia_crude_exports_kbd"], first_week)
    async with async_session() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        check = await load_crude_export_check(session, official)

    print("Thousand barrels a day\n")
    print(f"{'Week to':<12}{'Official':>9}{'Ours':>9}{'+ possible':>12}{'Loadings':>10}{'No draft':>10}")
    for week in check.weeks:
        if week.ours_kbd is None:
            print(f"{week.week_ending!s:<12}{week.official_kbd:>9.0f}{'unknown: we were not listening all week':>43}")
        else:
            print(f"{week.week_ending!s:<12}{week.official_kbd:>9.0f}{week.ours_kbd:>9.0f}{week.ours_possible_kbd:>12.0f}"
                  f"{week.loadings:>10}{week.unmeasured_calls:>10}")
    if check.share_pct is None:
        print("\nNo week to compare")
        return
    print(f"\nOver {check.compared_weeks} weeks we saw {check.share_pct:.0f}% of the official exports, "
          f"or {check.share_possible_pct:.0f}% with large tankers of unknown type")
    print("Ours by port:", ", ".join(f"{port.name} {port.ours_kbd:.0f}" for port in check.ports))


if __name__ == "__main__":
    asyncio.run(main())
