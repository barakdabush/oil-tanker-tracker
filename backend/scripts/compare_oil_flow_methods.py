"""Compare today's oil flow estimate with a repaired method, on the live fleet. Reads only, writes nothing.

Run where the database is, with the code of this version on PYTHONPATH:
    python scripts/compare_oil_flow_methods.py
"""

from __future__ import annotations

import asyncio
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, select, text

from app.config import settings
from app.database import async_session
from app.models import OilFlowEstimate, OilOnWaterSnapshot, Vessel
from app.services.draft_repair import drafts_are_repaired
from app.services.ship_records import is_latest_record
from app.services.vessel_cargo import is_gas_carrier
from app.utils.cargo import classify_tanker_hull, is_draft_physically_valid
from app.utils.oil_flow import DRAFTS_RELIABLE_SINCE, ShipSpec
from app.utils.oil_flow_spans import pooled, ship_activity
from app.utils.oil_on_water import OCEAN_MIN_DWT, OCEAN_MIN_LENGTH_M, FleetVessel, estimate_oil_on_water
from app.utils.port_zones import commercial_tanker_filter

WINDOW_DAYS = 115
SHIPS_PER_READ = 400
BOOTSTRAP_RUNS = 200
SIZES = ("VLCC", "Suezmax", "Aframax", "LR1", "MR", "Handysize", "Coastal")
# Banchero Costa, December 2026 (VLCC, Suezmax); Breakwave/Allied, mid-2026 (Aframax with LR2)
WORLD_SHIPS = {"VLCC": 925, "Suezmax": 655, "Aframax": 1239}

_DRAFTS = text("""
    SELECT DISTINCT ON (mmsi, day) mmsi, day, draft FROM vessel_draft_days
    WHERE mmsi = ANY(CAST(:mmsis AS bigint[])) AND day >= :since AND day < :today
    ORDER BY mmsi, day, last_seen DESC
""")
_CALLS = text("SELECT outcome, count(*) FROM port_calls WHERE departure_time > now() - interval '30 days' GROUP BY 1 ORDER BY 2 DESC")


def size_of(ship) -> str:
    size = classify_tanker_hull(ship.length, ship.beam)
    return "VLCC" if size == "ULCC" else size or "Unknown"


def is_gas(ship) -> bool:
    return is_gas_carrier(ship) or ship.tanker_type in ("lng", "lpg")


async def read_ships(session, since):
    columns = [c for c in Vessel.__table__.columns if c.name not in ("destination", "callsign", "flag")]
    rows = await session.execute(
        select(*columns).where(
            Vessel.ship_type.in_(settings.AIS_TANKER_TYPES), Vessel.last_seen >= since,
            commercial_tanker_filter(Vessel), is_latest_record(Vessel),
        )
    )
    return [r for r in rows if (r.length or 0) >= OCEAN_MIN_LENGTH_M or (r.dwt or 0) >= OCEAN_MIN_DWT]


async def read_activity(session, ships, since, today):
    """``{MMSI: its activity}``, a few hundred ships at a time."""
    activity = {}
    for start in range(0, len(ships), SHIPS_PER_READ):
        chunk = {s.mmsi: s for s in ships[start : start + SHIPS_PER_READ]}
        drafts = defaultdict(list)
        for mmsi, day, draft in await session.execute(_DRAFTS, {"mmsis": list(chunk), "since": since, "today": today}):
            if is_draft_physically_valid(draft, chunk[mmsi].length):
                drafts[mmsi].append((day, draft))
        for mmsi, series in drafts.items():
            s = chunk[mmsi]
            spec = ShipSpec(mmsi, s.length, s.beam, s.dwt, s.own_empty_draft, s.own_full_draft)
            activity[mmsi] = ship_activity(spec, series)
    return activity


def stock_of(ships, now):
    return estimate_oil_on_water([
        FleetVessel(
            mmsi=s.mmsi, length_m=s.length, beam_m=s.beam, dwt=s.dwt, draft_m=s.draft, own_empty_draft=s.own_empty_draft,
            own_full_draft=s.own_full_draft, cargo_status=s.cargo_status, operational_state=s.operational_state,
            age_hours=(now - s.last_seen).total_seconds() / 3600,
            eta_hours_ahead=(s.eta - now).total_seconds() / 3600 if s.eta else None,
        )
        for s in ships
    ])


def flow_range(groups, fleet) -> tuple[float, float, float]:
    """Barrels per day of a fleet that moves oil like the measured ships, with a 95% range over the choice of ships."""
    def flow(pick):
        total = 0.0
        for size, ships in groups.items():
            used = pooled(pick(ships))
            total += used.barrels_moved / used.ship_days * fleet[size] if used.ship_days else 0.0
        return total
    rng = random.Random(1)
    runs = sorted(flow(lambda ships: rng.choices(ships, k=len(ships))) for _ in range(BOOTSTRAP_RUNS))
    return flow(lambda ships: ships), runs[int(0.025 * len(runs))], runs[int(0.975 * len(runs))]


async def main() -> None:
    now = datetime.now(timezone.utc)
    today = now.date()
    async with async_session() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        repaired = await drafts_are_repaired(session)
        since = max(today - timedelta(days=WINDOW_DAYS), DRAFTS_RELIABLE_SINCE if not repaired else datetime.min.date())
        ships = await read_ships(session, now - timedelta(days=WINDOW_DAYS))
        oil = [s for s in ships if not is_gas(s)]
        activity = await read_activity(session, oil, since, today)
        calls = (await session.execute(_CALLS)).all()
        flow = (await session.execute(select(OilFlowEstimate).order_by(desc(OilFlowEstimate.time)).limit(1))).scalar_one_or_none()
        snapshot = (await session.execute(select(OilOnWaterSnapshot).order_by(desc(OilOnWaterSnapshot.time)).limit(1))).scalar_one_or_none()

    print(f"Old drafts repaired: {repaired}. Drafts used from {since}")
    print("Port calls, last 30 days:", ", ".join(f"{outcome} {count}" for outcome, count in calls) or "none")
    everything, only_oil = stock_of(ships, now), stock_of(oil, now)
    print(f"\nOil on water, million bbl: stored {(snapshot.total_bbl if snapshot else 0) / 1e6:.0f}, "
          f"recalculated {everything.total_bbl / 1e6:.0f}, without gas carriers {only_oil.total_bbl / 1e6:.0f}")

    seen = {days: Counter(size_of(s) for s in oil if now - s.last_seen <= timedelta(days=days)) for days in (7, 30, 90)}
    groups = defaultdict(list)
    for s in oil:
        if s.mmsi in activity and activity[s.mmsi].ship_days:
            groups[size_of(s)].append(activity[s.mmsi])
    print(f"\n{'Oil ships':<10}{'7 days':>8}{'30 days':>8}{'90 days':>8}{'World':>7}{'Measured':>10}{'Stale':>7}{'Days aboard':>13}{'kbbl/ship/day':>15}")
    for size in SIZES:
        used, measured = pooled(groups[size]), groups[size]
        print(
            f"{size:<10}{seen[7][size]:>8}{seen[30][size]:>8}{seen[90][size]:>8}{WORLD_SHIPS.get(size, '-'):>7}{len(measured):>10}"
            f"{sum(a.is_stale for a in measured) / max(1, len(measured)):>7.0%}"
            f"{used.barrel_days / used.barrels_moved if used.barrels_moved else 0:>13.1f}"
            f"{used.barrels_moved / used.ship_days / 1e3 if used.ship_days else 0:>15.1f}"
        )
    print("\nOil moved, million barrels a day")
    if flow and flow.flow_bbl_d:
        print(f"  Today's method, stored             {flow.flow_bbl_d / 1e6:6.1f}")
    world = {size: WORLD_SHIPS.get(size, seen[90][size]) for size in SIZES}
    for label, fleet in (("ships heard in 30 days", seen[30]), ("ships heard in 90 days", seen[90]), ("world fleet of large ships", world)):
        middle, low, high = flow_range(groups, fleet)
        print(f"  Repaired, {label:<26}{middle / 1e6:5.1f}  ({low / 1e6:.1f}-{high / 1e6:.1f})")


if __name__ == "__main__":
    asyncio.run(main())
