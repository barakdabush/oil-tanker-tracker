"""Our own US crude exports, to compare with the official figure of the EIA.

By US law (the Jones Act) a foreign ship may not carry cargo from one US port to another. So a foreign tanker that
loads crude in the US exports it, and US ships, such as those from Alaska to California, are left out.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Mapping

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CargoEvent, DataCoverageDaily, OilFundamentalsWeekly, Port, PortCall, Vessel
from app.schemas.data_quality import CrudeExportCheck
from app.services.draft_repair import drafts_are_repaired
from app.services.ship_records import of_shown_ship
from app.utils.crude_export_check import DAYS, CrudeCall, compare
from app.utils.mmsi_mid import MID_TO_ISO2
from app.utils.oil_flow import DRAFTS_RELIABLE_SINCE
from app.utils.port_calls import LOADING, NO_DRAFT
from app.utils.tanker_types import CRUDE, CRUDE_SIZES, size_class

WEEKS = 12
US_PORTS = ("USA", "US", "United States")  # Ways ports.country names it
_US_MIDS = tuple(mid for mid, country in MID_TO_ISO2.items() if country == "US")
_AFTER_MID = 1_000_000
_SHIP = (Vessel.mmsi, Vessel.tanker_type, Vessel.dwt, Vessel.dwt_source, Vessel.length, Vessel.beam)


async def load_official_exports(db: AsyncSession) -> dict[date, float]:
    """``{last day of the week: thousand barrels a day}``, the newest weeks."""
    rows = await db.execute(
        select(OilFundamentalsWeekly.report_date, OilFundamentalsWeekly.eia_crude_exports_kbd)
        .where(OilFundamentalsWeekly.eia_crude_exports_kbd.isnot(None))
        .order_by(OilFundamentalsWeekly.report_date.desc())
        .limit(WEEKS)
    )
    return {day: kbd for day, kbd in rows}


def _crude_call(row, moment: datetime, barrels) -> CrudeCall | None:
    """None for a ship that does not carry crude out of the US."""
    if row.mmsi // _AFTER_MID in _US_MIDS:
        return None
    is_crude = row.tanker_type == CRUDE
    if not is_crude and (
        row.tanker_type is not None or size_class(row.dwt, row.dwt_source, row.length, row.beam) not in CRUDE_SIZES
    ):
        return None
    return CrudeCall(moment.astimezone(timezone.utc).date(), row.port, barrels, is_crude)


async def _load_calls(db: AsyncSession, port_ids: list[int], since: datetime, until: datetime) -> list[CrudeCall]:
    left = func.coalesce(CargoEvent.departure_time, CargoEvent.created_at)  # As on the page of a port
    loadings = await db.execute(
        select(*_SHIP, Port.name.label("port"), left.label("moment"), CargoEvent.estimated_volume_barrels.label("barrels"))
        .join(Vessel, Vessel.mmsi == CargoEvent.mmsi)
        .join(Port, Port.id == CargoEvent.port_id)
        .where(
            CargoEvent.port_id.in_(port_ids), CargoEvent.event_type == LOADING, left >= since, left < until,
            of_shown_ship(CargoEvent.mmsi),
        )
    )
    unmeasured = await db.execute(
        select(*_SHIP, Port.name.label("port"), PortCall.departure_time.label("moment"))
        .join(Vessel, Vessel.mmsi == PortCall.mmsi)
        .join(Port, Port.id == PortCall.port_id)
        .where(
            PortCall.port_id.in_(port_ids), PortCall.outcome == NO_DRAFT, PortCall.departure_time >= since,
            PortCall.departure_time < until, of_shown_ship(PortCall.mmsi),
        )
    )
    calls = [_crude_call(row, row.moment, row.barrels) for row in loadings]
    calls += [_crude_call(row, row.moment, None) for row in unmeasured]
    return [call for call in calls if call is not None]


async def load_crude_export_check(db: AsyncSession, official_kbd: Mapping[date, float]) -> CrudeExportCheck:
    if not official_kbd:
        return compare([], {}, {}, None, [])
    first_day = min(official_kbd) - timedelta(days=DAYS - 1)
    since = datetime.combine(first_day, datetime.min.time(), timezone.utc)
    until = datetime.combine(max(official_kbd) + timedelta(days=1), datetime.min.time(), timezone.utc)

    ports = {row.id: row.name for row in await db.execute(select(Port.id, Port.name).where(Port.country.in_(US_PORTS)))}
    first_call = (
        await db.execute(select(func.min(PortCall.departure_time)).where(PortCall.port_id.in_(ports)))
    ).scalar()
    listening_since = first_call.astimezone(timezone.utc).date() if first_call else None
    if listening_since and not await drafts_are_repaired(db):
        listening_since = max(listening_since, DRAFTS_RELIABLE_SINCE)
    coverage = await db.execute(
        select(DataCoverageDaily.stat_date, DataCoverageDaily.status).where(DataCoverageDaily.stat_date >= first_day)
    )
    calls = await _load_calls(db, list(ports), since, until)
    return compare(calls, official_kbd, {day: status for day, status in coverage}, listening_since, sorted(set(ports.values())))
