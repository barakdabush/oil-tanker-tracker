"""What borrowing deadweight from sister ships would change on the live fleet. Reads only, writes nothing.

Run where the database is, with the code of this version on PYTHONPATH:
    python scripts/preview_sister_ships.py [hours since last seen, default 168]
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import select, text

from app.database import async_session
from app.models import Vessel
from app.services import vessel_registry_fetcher as fetcher
from app.services.vessel_cargo import cargo_weight
from app.utils.cargo import DWT_SOURCE_SISTERS
from app.utils.port_zones import commercial_tanker_filter
from app.utils.sister_ships import SisterShips
from app.utils.tanker_types import size_class

SIZES = ["VLCC", "Suezmax", "Aframax", "Panamax", "MR", "Handy", "Small", None]


def with_sister_deadweight(ship, entry, sisters):
    """The ship after the daily job, if this feature is what gives it a deadweight; else unchanged."""
    changes = fetcher.changes_for_vessel(ship, entry, sisters) or {}
    if changes.get("dwt_source") != DWT_SOURCE_SISTERS:
        return ship
    return SimpleNamespace(**(vars(ship) | changes))


def known(ship):
    """Whether tanker type, cargo weight and laden/ballast are known."""
    return (ship.tanker_type is not None, cargo_weight(ship) is not None, ship.cargo_status in ("laden", "ballast"))


def report(before, after):
    measures = {
        "Has cargo weight": lambda flags: flags[1],
        "Has all three": all,
        "Missing something": lambda flags: not all(flags),
        "No info at all": lambda flags: not any(flags),
    }
    flags_before, flags_after = [known(s) for s in before], [known(s) for s in after]
    groups = [size_class(s.dwt, s.dwt_source, s.length, s.beam) for s in before]
    lines = [f"Ships: {len(before)}", f"{'':<20}{'Before':>8}{'After':>8}{'Change':>8}"]
    for name, measure in measures.items():
        old, new = (sum(bool(measure(f)) for f in flags) for flags in (flags_before, flags_after))
        lines.append(f"{name:<20}{old:>8}{new:>8}{new - old:>+8}")
    lines += ["", "Ships with a cargo weight, by size", f"{'Size':<10}{'Ships':>8}{'Before':>8}{'After':>8}"]
    for size in SIZES:
        rows = [i for i, group in enumerate(groups) if group == size]
        old, new = (sum(flags[i][1] for i in rows) for flags in (flags_before, flags_after))
        lines.append(f"{size or 'Unknown':<10}{len(rows):>8}{old:>8}{new:>8}")
    return "\n".join(lines)


async def read_ships(hours: float):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    async with async_session() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        rows = await session.execute(
            select(*Vessel.__table__.columns).where(
                Vessel.last_lat.isnot(None), Vessel.last_lon.isnot(None), Vessel.last_seen >= cutoff,
                commercial_tanker_filter(Vessel),
            )
        )
        return [SimpleNamespace(**row._mapping) for row in rows]


async def main(hours: float) -> None:
    ships = await read_ships(hours)
    sisters = SisterShips()
    wanted_imos = {s.imo for s in ships if s.imo}
    job = fetcher.VesselRegistryFetcher()
    entries = await job._download(
        fetcher.REGISTRY_CSV_URL, lambda lines: fetcher.parse_registry_csv(lines, wanted_imos, sisters)
    )
    await job._download(fetcher.US_FLEET_CSV_URL, lambda lines: fetcher.add_us_fleet(entries, lines, wanted_imos))
    print(report(ships, [with_sister_deadweight(s, entries.get(s.imo), sisters) for s in ships]))


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 168))
