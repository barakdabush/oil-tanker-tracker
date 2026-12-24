"""Fill real deadweights from an open ship register, matched by IMO number.

Source: Kim, Hyoungchul (2026), "Vessels: Vessel Identifiers and Characteristics",
https://github.com/hchulkim/vessels (GPL-2.0), built from EU MRV, INTERTANKO, MarineVessels,
Wikidata and others. It is downloaded at run time, not kept in this repository.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import tempfile
from typing import Iterable, Optional

import httpx
from sqlalchemy import select, update

from app.database import async_session
from app.models import Vessel
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.vessel_registry import RegistryEntry, match_registry

logger = logging.getLogger(__name__)

REGISTRY_CSV_URL = "https://raw.githubusercontent.com/hchulkim/vessels/main/data/vessels.csv"
RUN_INTERVAL_SECONDS = 24 * 60 * 60
RETRY_SECONDS = 60 * 60
STARTUP_DELAY_SECONDS = 60
UPDATE_CHUNK = 200


def _positive(raw: Optional[str]) -> Optional[float]:
    try:
        number = float(raw or "")
    except ValueError:
        return None
    return number if 0 < number < 1_000_000 else None


def parse_registry_csv(lines: Iterable[str], wanted_imos: set[int]) -> dict[int, RegistryEntry]:
    """Register rows for the wanted IMO numbers that carry a deadweight or gross tonnage."""
    entries: dict[int, RegistryEntry] = {}
    for row in csv.DictReader(lines):
        if not row["imo"].isdigit() or int(row["imo"]) not in wanted_imos:
            continue
        deadweight, gross_tonnage = _positive(row["deadweight"]), _positive(row["gross_tonnage"])
        if deadweight or gross_tonnage:
            imo = int(row["imo"])
            entries[imo] = RegistryEntry(imo, (row["ship_type"] or "").strip(), deadweight, gross_tonnage)
    return entries


def changes_for_vessel(vessel, entry: RegistryEntry) -> Optional[dict]:
    """The columns to write for one ship, or None when it is already up to date."""
    match = match_registry(
        entry,
        name=vessel.name,
        length=vessel.length,
        beam=vessel.beam,
        dwt=vessel.dwt,
        dwt_source=vessel.dwt_source,
    )
    if match is None:
        return None
    changes: dict = {"is_gas_carrier": match.is_gas_carrier}
    if match.dwt is not None:
        changes |= {"dwt": match.dwt, "dwt_source": match.dwt_source}
    if all(getattr(vessel, column) == value for column, value in changes.items()):
        return None
    return changes


class VesselRegistryFetcher:
    """Once a day, matches the fleet against the register."""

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
                        Vessel.dwt, Vessel.dwt_source, Vessel.is_gas_carrier,
                    )
                    .where(Vessel.imo.isnot(None))
                    .order_by(Vessel.mmsi)
                )
            ).all()
        entries = await self._download({v.imo for v in vessels})
        updates = [
            (v.mmsi, changes)
            for v in vessels
            if v.imo in entries and (changes := changes_for_vessel(v, entries[v.imo]))
        ]
        for start in range(0, len(updates), UPDATE_CHUNK):
            chunk = updates[start : start + UPDATE_CHUNK]
            await run_with_deadlock_retry(lambda: self._store(chunk), label="vessel_registry")
        logger.info(f"Ship register: {len(entries)} of {len(vessels)} ships matched, {len(updates)} updated.")
        return len(updates)

    async def _download(self, wanted_imos: set[int]) -> dict[int, RegistryEntry]:
        """Stream the 25 MB file through disk, so the worker never holds it in memory."""
        with tempfile.TemporaryFile("w+b") as raw_file:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                async with client.stream("GET", REGISTRY_CSV_URL) as response:
                    response.raise_for_status()
                    async for block in response.aiter_bytes():
                        raw_file.write(block)
            raw_file.seek(0)
            text_lines = (line.decode("utf-8", errors="replace") for line in raw_file)
            entries = await asyncio.to_thread(parse_registry_csv, text_lines, wanted_imos)
        if wanted_imos and not entries:
            raise ValueError("the register matched none of our ships")
        return entries

    async def _store(self, updates: list[tuple[int, dict]]) -> None:
        async with async_session() as session:
            for mmsi, changes in updates:
                await session.execute(update(Vessel).where(Vessel.mmsi == mmsi).values(**changes))
            await session.commit()
