"""The sanctions lists we hold, read as one: every check of a ship uses ``LISTINGS`` (docs/sanctions.md).

Each list keeps its own table, because its fetcher deletes the ships that its own file no longer has.
"""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import BigInteger, Date, String, cast, func, literal, null, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OfacSanctionedVessel, SanctionsListCopy, UkSanctionedVessel
from app.schemas import SanctionsListAge
from app.services.ofac_fetcher import clean_ofac_program

US, UK = "US", "UK"
LISTS = (US, UK)  # The order in which they are shown

_COUNTRY_NAMES = {"Democratic People's Republic of Korea": "North Korea"}

LISTINGS = union_all(
    select(
        literal(US).label("listed_by"),
        OfacSanctionedVessel.imo,
        OfacSanctionedVessel.mmsi,
        OfacSanctionedVessel.name,
        OfacSanctionedVessel.program,
        OfacSanctionedVessel.callsign,
        cast(null(), String).label("measures"),
        cast(null(), Date).label("listed_since"),  # Not in the US file
    ),
    select(
        literal(UK),
        UkSanctionedVessel.imo,
        cast(null(), BigInteger),
        UkSanctionedVessel.name,
        UkSanctionedVessel.regime,
        cast(null(), String),
        UkSanctionedVessel.measures,
        UkSanctionedVessel.designated_on,
    ),
).subquery("sanction_listings")


def _uk_program(regime: str) -> str:
    """'The Russia (Sanctions) (EU Exit) Regulations 2019' -> 'Russia sanctions'."""
    match = re.match(r"(?:The )?(.+?) \(Sanctions\)", regime)
    return f"{_COUNTRY_NAMES.get(match[1], match[1])} sanctions" if match else regime


def plain_program(listed_by: str, program: Optional[str]) -> str:
    if listed_by == UK:
        return _uk_program(program or "UK sanctions")
    return clean_ofac_program(program) or "OFAC SDN"


async def load_list_ages(session: AsyncSession) -> list[SanctionsListAge]:
    """The lists we really hold. One that was never loaded is left out, as nothing was checked against it."""
    held = union_all(
        select(
            literal(US).label("listed_by"),
            func.count().label("ships"),
            cast(null(), Date).label("list_date"),
            func.max(OfacSanctionedVessel.updated_at).label("checked_at"),
        ),
        select(
            SanctionsListCopy.listed_by,
            select(func.count()).select_from(UkSanctionedVessel).scalar_subquery(),
            SanctionsListCopy.list_date,
            SanctionsListCopy.checked_at,
        ).where(SanctionsListCopy.listed_by == UK),
    )
    rows = (await session.execute(held)).all()
    ages = {row.listed_by: SanctionsListAge.model_validate(row, from_attributes=True) for row in rows if row.ships}
    return [ages[name] for name in LISTS if name in ages]
