"""Counts of the ships that are shown, for every screen and text that names them."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AISGap, CargoEvent, STSEvent, Vessel
from app.schemas import FleetStatus
from app.services.ship_records import is_latest_record, of_shown_ship
from app.services.vessel_state_classifier import DARK_AGE_HOURS
from app.utils.dark_ships import possibly_dark, silent_for_unclear_reason
from app.utils.port_calls import BERTHED_STATE
from app.utils.port_zones import commercial_tanker_filter

# The states of the classifier, for ships that we still hear. Any other state, or none, counts as unknown
STATES_BY_GROUP = {
    "in_transit": ("in_transit_laden", "in_transit_ballast", "in_transit_unknown"),
    "at_port": (BERTHED_STATE,),
    "waiting": ("anchored_waiting",),
    "stopped_at_sea": ("idle_drifting", "floating_storage", "sts_transfer"),
}
_KNOWN_STATES = [state for states in STATES_BY_GROUP.values() for state in states]


def fleet_query(now: datetime) -> Select:
    """Every ship in exactly one group: what it does while we hear it, else what its silence means.

    The classifier no longer looks at a ship that was silent for 48 hours, so the state of a silent ship is
    old and is not used.
    """
    open_gap = (
        select(AISGap.mmsi, AISGap.status, AISGap.silence_reason)
        .where(AISGap.gap_end.is_(None), of_shown_ship(AISGap.mmsi))
        .distinct(AISGap.mmsi)
        .order_by(AISGap.mmsi, desc(AISGap.gap_start))
        .subquery("open_gap")
    )
    heard = func.coalesce(Vessel.last_seen >= now - timedelta(hours=DARK_AGE_HOURS), False)
    state_known = func.coalesce(Vessel.operational_state.in_(_KNOWN_STATES), False)
    out_of_range = func.coalesce(open_gap.c.status == "out_of_coverage", False)
    judged = or_(possibly_dark(open_gap.c), silent_for_unclear_reason(open_gap.c), out_of_range)

    def ships(*conditions):
        return func.count().filter(*conditions)

    return (
        select(
            func.count().label("total_vessels"),
            *(ships(heard, Vessel.operational_state.in_(states)).label(group) for group, states in STATES_BY_GROUP.items()),
            ships(heard, ~state_known).label("state_unknown"),
            ships(~heard, possibly_dark(open_gap.c)).label("currently_dark"),
            ships(~heard, silent_for_unclear_reason(open_gap.c)).label("silent_unclear"),
            ships(~heard, out_of_range).label("out_of_range"),
            ships(~heard, ~judged).label("silent_not_judged"),
            ships(Vessel.cargo_status == "laden").label("loaded"),
            ships(Vessel.cargo_status == "ballast").label("ballast"),
        )
        .select_from(Vessel)
        .outerjoin(open_gap, open_gap.c.mmsi == Vessel.mmsi)
        .where(commercial_tanker_filter(Vessel), is_latest_record(Vessel))
    )


async def load_fleet_status(db: AsyncSession) -> FleetStatus:
    """Each ship counts once. River barges and small craft are left out."""
    row = (await db.execute(fleet_query(datetime.now(timezone.utc)))).one()
    return FleetStatus(**row._mapping)


async def count_ongoing_sts(db: AsyncSession) -> int:
    query = select(func.count()).where(
        STSEvent.status.in_(["detected", "ongoing"]),
        STSEvent.end_time.is_(None),
        of_shown_ship(STSEvent.vessel_a_mmsi),
        of_shown_ship(STSEvent.vessel_b_mmsi),
    )
    return (await db.execute(query)).scalar() or 0


async def load_cargo_moved(db: AsyncSession, since: datetime) -> tuple[int, float]:
    """``(port calls with cargo, barrels loaded and unloaded)``."""
    query = select(func.count(), func.coalesce(func.sum(CargoEvent.estimated_volume_barrels), 0)).where(
        and_(CargoEvent.created_at > since, of_shown_ship(CargoEvent.mmsi))
    )
    events, barrels = (await db.execute(query)).one()
    return events, float(barrels)
