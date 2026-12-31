"""Give every deadweight a source where one exists, and every ship its tanker type, once a day.

Source: Kim, Hyoungchul (2026), "Vessels: Vessel Identifiers and Characteristics",
https://github.com/hchulkim/vessels (GPL-2.0), built from EU MRV, INTERTANKO, MarineVessels,
Wikidata and others. It is downloaded at run time, not kept in this repository.

Ships that no source knows borrow the deadweight of register ships of the same size (app/utils/sister_ships.py).
The US Maritime Administration's list of US-flag ships (public domain, April 2023) fills some gaps.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import tempfile
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Optional, TypeVar

import httpx
from sqlalchemy import select, update

from app.database import async_session
from app.models import Vessel
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.cargo import (
    DWT_SOURCE_HORMUZ_NOW,
    DWT_SOURCE_SISTERS,
    DWT_SOURCE_US_FLEET,
    estimate_dwt_from_dimensions,
    is_another_ships_dwt,
)
from app.utils.gas_carriers import gas_carrier_reason
from app.utils.sister_ships import SisterShips
from app.utils.tanker_types import SOURCE_HORMUZ_NOW, classify_tanker, is_other_ship_kind, is_surely_no_tanker, size_class
from app.utils.vessel_registry import RegistryEntry, match_registry

logger = logging.getLogger(__name__)

T = TypeVar("T")

REGISTRY_CSV_URL = "https://raw.githubusercontent.com/hchulkim/vessels/main/data/vessels.csv"
US_FLEET_CSV_URL = (
    "https://raw.githubusercontent.com/jordanbell2357/uscg-nais-data/main/MARAD/DS_USFlag-Fleet_2023_04_10a.csv"
)
RUN_INTERVAL_SECONDS = 24 * 60 * 60
RETRY_SECONDS = 60 * 60
STARTUP_DELAY_SECONDS = 60
UPDATE_CHUNK = 200
OTHER_KIND_SEEN_DAYS = 2
_VERIFIED_SOURCE = "eu_mrv"


def _positive(raw: Optional[str]) -> Optional[float]:
    try:
        number = float((raw or "").replace(",", ""))
    except ValueError:
        return None
    return number if 0 < number < 1_000_000 else None


def parse_registry_csv(
    lines: Iterable[str], wanted_imos: set[int], sisters: Optional[SisterShips] = None
) -> dict[int, RegistryEntry]:
    """Register rows for the wanted IMO numbers that carry a tonnage or a ship type.

    ``sisters`` collects the hull sizes of every row, wanted or not.
    """
    entries: dict[int, RegistryEntry] = {}
    for row in csv.DictReader(lines):
        if sisters is not None:
            sisters.add(
                row["imo"], row["ship_type"] or "", _positive(row.get("length")), _positive(row.get("beam")),
                _positive(row["deadweight"]),
            )
        if not row["imo"].isdigit() or int(row["imo"]) not in wanted_imos:
            continue
        deadweight, gross_tonnage = _positive(row["deadweight"]), _positive(row["gross_tonnage"])
        ship_type = (row["ship_type"] or "").strip()
        if deadweight or gross_tonnage or ship_type:
            imo = int(row["imo"])
            entries[imo] = RegistryEntry(
                imo,
                ship_type,
                deadweight,
                gross_tonnage,
                draught=_positive(row.get("ship_draught")),
                is_type_verified=_VERIFIED_SOURCE in (row.get("sources") or ""),
                mmsi=int(mmsi) if (mmsi := row.get("mmsi") or "").isdigit() else None,
            )
    return entries


def add_us_fleet(entries: dict[int, RegistryEntry], lines: Iterable[str], wanted_imos: set[int]) -> None:
    """Add deadweights from the US-flag fleet list for ships the register has none for."""
    for row in csv.DictReader(lines):
        raw_imo, deadweight = (row["IMO NUMBER"] or "").strip(), _positive(row["Deadweight Tons"])
        if not raw_imo.isdigit() or int(raw_imo) not in wanted_imos or not deadweight:
            continue
        imo = int(raw_imo)
        known = entries.get(imo)
        if known is None or not known.deadweight:
            ship_type = known.ship_type if known else (row["Ship Type"] or "").strip()
            filled = replace(known or RegistryEntry(imo, "", None, None), ship_type=ship_type, deadweight=deadweight)
            entries[imo] = replace(filled, gross_tonnage=_positive(row["Gross Tons"]), deadweight_source=DWT_SOURCE_US_FLEET)


def known_source(vessel) -> Optional[str]:
    """Where the stored deadweight came from; None when it is our guess.

    Values stored before sources were recorded are told apart by rounding: our guesses are whole
    hundreds of tonnes, and hormuz.now is the only feed that reports deadweight.
    """
    if vessel.dwt_source:
        return vessel.dwt_source
    return DWT_SOURCE_HORMUZ_NOW if vessel.dwt and vessel.dwt % 100 else None


def _is_other_ship(vessel, entry: Optional[RegistryEntry]) -> bool:
    return entry is not None and is_surely_no_tanker(
        entry.ship_type, is_type_verified=entry.is_type_verified, is_same_mmsi=entry.mmsi == vessel.mmsi
    )


def changes_for_vessel(
    vessel, entry: Optional[RegistryEntry], sisters: Optional[SisterShips] = None
) -> Optional[dict]:
    """The columns to write for one ship, or None when it is already up to date."""
    source = known_source(vessel)
    changes: dict = {"dwt_source": source, "registered_draft": None, "is_other_ship": _is_other_ship(vessel, entry) or None}
    if is_another_ships_dwt(vessel.dwt, source, vessel.length, vessel.beam):
        source = None
        changes |= {"dwt": estimate_dwt_from_dimensions(vessel.length, vessel.beam), "dwt_source": None}
    elif source in (None, DWT_SOURCE_SISTERS):  # A borrowed figure is worked out again each time
        source = changes["dwt_source"] = None
        changes["dwt"] = estimate_dwt_from_dimensions(vessel.length, vessel.beam) or vessel.dwt
    match = entry and match_registry(
        entry,
        name=vessel.name,
        length=vessel.length,
        beam=vessel.beam,
        dwt_source=source,
    )
    if match:
        changes["is_gas_carrier"] = match.is_gas_carrier
        changes["registered_draft"] = match.full_draft
        if match.dwt is not None:
            changes |= {"dwt": match.dwt, "dwt_source": match.dwt_source}
    is_gas = (
        match.is_gas_carrier if match
        else vessel.is_gas_carrier or gas_carrier_reason(vessel.name, vessel.length, vessel.beam, vessel.max_draft)
    )
    if sisters and changes["dwt_source"] is None and not is_gas and not changes["is_other_ship"]:
        borrowed = sisters.deadweight(vessel.length, vessel.beam)
        if borrowed:
            changes |= {"dwt": borrowed, "dwt_source": DWT_SOURCE_SISTERS}
    changes["tanker_type"], changes["tanker_type_source"] = classify_tanker(
        register_type=match.ship_type if match else None,
        feed_type=vessel.tanker_type if vessel.tanker_type_source == SOURCE_HORMUZ_NOW else None,
        name=vessel.name,
        length=vessel.length,
        beam=vessel.beam,
        max_draft=vessel.max_draft,
        size=size_class(changes.get("dwt", vessel.dwt), changes["dwt_source"], vessel.length, vessel.beam),
    )
    if all(getattr(vessel, column) == value for column, value in changes.items()):
        return None
    return changes


def ships_of_another_kind(vessels, entries: dict[int, RegistryEntry]) -> list[str]:
    """Ships that report as tankers but that the register calls something else, for a manual check. Some are hidden."""
    return [
        f"{v.name or v.mmsi} (MMSI {v.mmsi}, IMO {v.imo}): {entries[v.imo].ship_type}"
        f"{', hidden' if _is_other_ship(v, entries[v.imo]) else ''}"
        for v in vessels
        if v.imo in entries and is_other_ship_kind(entries[v.imo].ship_type)
    ]


class VesselRegistryFetcher:
    """Matches the fleet by IMO number against the register, and refreshes our guesses for the rest."""

    async def run_periodic(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_SECONDS)
        while True:
            try:
                await self.fetch_and_store()
                await asyncio.sleep(RUN_INTERVAL_SECONDS)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Ship register fetch error: {e}")
                await asyncio.sleep(RETRY_SECONDS)

    async def fetch_and_store(self) -> int:
        """Download the register and update matching ships. Returns how many changed."""
        async with async_session() as session:
            vessels = (
                await session.execute(
                    select(
                        Vessel.mmsi, Vessel.imo, Vessel.name, Vessel.length, Vessel.beam,
                        Vessel.dwt, Vessel.dwt_source, Vessel.is_gas_carrier, Vessel.registered_draft,
                        Vessel.max_draft, Vessel.tanker_type, Vessel.tanker_type_source, Vessel.last_seen, Vessel.is_other_ship,
                    )
                    .order_by(Vessel.mmsi)
                )
            ).all()
        wanted_imos = {v.imo for v in vessels if v.imo}
        sisters = SisterShips()
        entries = await self._download(REGISTRY_CSV_URL, lambda lines: parse_registry_csv(lines, wanted_imos, sisters))
        if wanted_imos and not entries:
            raise ValueError("the register matched none of our ships")
        try:
            await self._download(US_FLEET_CSV_URL, lambda lines: add_us_fleet(entries, lines, wanted_imos))
        except (httpx.HTTPError, KeyError) as e:
            logger.warning(f"US fleet list not read, using the ship register alone: {e!r}")
        seen_lately = datetime.now(timezone.utc) - timedelta(days=OTHER_KIND_SEEN_DAYS)
        others = ships_of_another_kind([v for v in vessels if v.last_seen and v.last_seen >= seen_lately], entries)
        if others:
            logger.info(f"Ship register: {len(others)} tracked ships are no tankers there: {'; '.join(others)}")
        updates = [(v.mmsi, changes) for v in vessels if (changes := changes_for_vessel(v, entries.get(v.imo), sisters))]
        for start in range(0, len(updates), UPDATE_CHUNK):
            chunk = updates[start : start + UPDATE_CHUNK]
            await run_with_deadlock_retry(lambda: self._store(chunk), label="vessel_registry")
        logger.info(f"Ship register: {len(entries)} of {len(vessels)} ships matched, {len(updates)} updated.")
        return len(updates)

    async def _download(self, url: str, read_lines: Callable[[Iterable[str]], T]) -> T:
        """Stream a file through disk (the register is 25 MB), so the worker never holds it in memory."""
        with tempfile.TemporaryFile("w+b") as raw_file:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    async for block in response.aiter_bytes():
                        raw_file.write(block)
            raw_file.seek(0)
            text_lines = (line.decode("utf-8-sig", errors="replace") for line in raw_file)
            return await asyncio.to_thread(read_lines, text_lines)

    async def _store(self, updates: list[tuple[int, dict]]) -> None:
        async with async_session() as session:
            for mmsi, changes in updates:
                await session.execute(update(Vessel).where(Vessel.mmsi == mmsi).values(**changes))
            await session.commit()
