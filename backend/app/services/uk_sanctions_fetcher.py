"""Keep our copy of the ships on the UK Sanctions List (docs/sanctions.md).

The file is about 50 MB and the server is small, so it is only downloaded when it changed, to disk, and read
row by row. A file that looks wrong never replaces the copy we have.
"""

import asyncio
import csv
import logging
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import httpx
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import SanctionsListCopy, UkSanctionedVessel
from app.services.sanctions_lists import UK
from app.services.sts_sanction_marks import mark_earlier_meetings
from app.types.sanctions import UkSanctionsFile, UkShip
from app.utils.mmsi_mid import is_valid_imo

logger = logging.getLogger(__name__)

UK_LIST_URL = "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv"
_RUN_EVERY_S = 12 * 60 * 60  # Also after a failure, as each try can cost 50 MB
_STARTUP_DELAY_S = 40
_MAX_BYTES = 200 * 1024 * 1024
_MIN_SHIPS = 300  # 693 on 23 December 2026
_MIN_SHARE_OF_LAST = 0.8  # Fewer ships than this share of our copy looks like a broken file

_NAME_COLUMNS = ("Name 1", "Name 2", "Name 3", "Name 4", "Name 5", "Name 6")  # The last name comes last
_COLUMNS = (
    *_NAME_COLUMNS, "Unique ID", "Name type", "Regime Name", "Designation Type", "Sanctions Imposed",
    "Date Designated", "IMO number",
)


class BadSanctionsFile(ValueError):
    """The file cannot be trusted, so our copy stays."""


def _read_date(text: str, form: str) -> Optional[date]:
    try:
        return datetime.strptime(text.strip(), form).date()
    except ValueError:
        return None


def _read_imo(text: str) -> Optional[int]:
    """'IMO9562233' or '9562233'."""
    match = re.fullmatch(r"(?:IMO)?\s*(\d{7})", text.strip(), re.IGNORECASE)
    return int(match[1]) if match and is_valid_imo(int(match[1])) else None


def _read_measures(text: str) -> list[str]:
    """Each measure once, without the reference to another column."""
    measures = (re.sub(r"\s*:\s*\(?see 'Other Information'\)?", "", part, flags=re.IGNORECASE) for part in text.split("|"))
    return list(dict.fromkeys(measure.strip() for measure in measures if measure.strip()))


def _ship_rows(lines: Iterator[str]) -> Iterator[dict[str, str]]:
    reader = csv.reader(lines)
    header = next(reader, [])
    missing = [name for name in _COLUMNS if name not in header]
    if missing:
        raise BadSanctionsFile(f"columns are missing: {missing}")
    places = {name: header.index(name) for name in _COLUMNS}
    for row in reader:
        if len(row) == len(header) and row[places["Designation Type"]].strip().lower() == "ship":
            yield {name: row[place].strip() for name, place in places.items()}


def _add_row(ships: dict[str, UkShip], row: dict[str, str]) -> None:
    """A ship has one row per name, or several, so the rows are joined by its ID."""
    name = " ".join(filter(None, (row[column] for column in _NAME_COLUMNS)))
    if not row["Unique ID"] or not name:
        return
    is_primary = row["Name type"].lower() == "primary name"
    ship = ships.setdefault(row["Unique ID"], UkShip(uid=row["Unique ID"], name=name, regime=row["Regime Name"]))
    if is_primary and not ship.has_primary_name:
        ship.name, ship.has_primary_name = name, True
    ship.imo = ship.imo or _read_imo(row["IMO number"])
    ship.designated_on = ship.designated_on or _read_date(row["Date Designated"], "%d/%m/%Y")
    ship.measures = list(dict.fromkeys(ship.measures + _read_measures(row["Sanctions Imposed"])))


def read_uk_list(path: Path) -> UkSanctionsFile:
    ships: dict[str, UkShip] = {}
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as lines:
        list_date = _read_date(lines.readline().rpartition("Report Date:")[2].strip(' ",\r\n'), "%d-%b-%Y")
        if list_date is None:
            raise BadSanctionsFile("the first line has no report date")
        try:
            for row in _ship_rows(lines):
                _add_row(ships, row)
        except csv.Error as e:
            raise BadSanctionsFile(f"not a readable CSV file: {e}") from e
    return UkSanctionsFile(list_date, list(ships.values()))


async def _download(client: httpx.AsyncClient, known_etag: Optional[str], path: Path) -> Optional[str]:
    """Save the file, and return its ETag. None: it did not change since ``known_etag``."""
    headers = {"User-Agent": "OilTankerTracker/1.0"} | ({"If-None-Match": known_etag} if known_etag else {})
    async with client.stream("GET", UK_LIST_URL, headers=headers) as response:
        if response.status_code == httpx.codes.NOT_MODIFIED:
            return None
        response.raise_for_status()
        size = 0
        with open(path, "wb") as file:
            async for chunk in response.aiter_bytes(64 * 1024):
                size += len(chunk)
                if size > _MAX_BYTES:
                    raise BadSanctionsFile(f"larger than {_MAX_BYTES // 1024 ** 2} MB")
                file.write(chunk)
        return response.headers.get("ETag") or ""


async def store_uk_list(session: AsyncSession, found: UkSanctionsFile, etag: str, now: datetime) -> int:
    """Replace our copy, or refuse a file with far fewer ships. Returns the ships that can be matched."""
    ships = sum(ship.imo is not None for ship in found.ships)
    copy = await session.get(SanctionsListCopy, UK)
    needed = max(_MIN_SHIPS, _MIN_SHARE_OF_LAST * copy.ships if copy else 0)
    if ships < needed:
        raise BadSanctionsFile(f"only {ships} ships with an IMO number, at least {needed:.0f} expected")
    await session.execute(delete(UkSanctionedVessel))
    await session.execute(
        insert(UkSanctionedVessel),
        [
            {
                "uid": ship.uid[:32], "imo": ship.imo, "name": ship.name[:255], "regime": ship.regime[:255],
                "measures": ", ".join(ship.measures)[:255] or None, "designated_on": ship.designated_on,
            }
            for ship in found.ships
        ],
    )
    await session.merge(
        SanctionsListCopy(listed_by=UK, list_date=found.list_date, checked_at=now, etag=etag[:128] or None, ships=ships)
    )
    return ships


class UkSanctionsFetcher:
    async def run_periodic(self) -> None:
        await asyncio.sleep(_STARTUP_DELAY_S)
        while True:
            try:
                await self.fetch_and_store()
            except Exception as e:
                logger.error(f"UK sanctions list not updated, the last copy stays: {type(e).__name__}: {str(e)[:300]}")
            await asyncio.sleep(_RUN_EVERY_S)

    async def fetch_and_store(self) -> bool:
        """Returns whether there was a new file."""
        async with async_session() as session:
            copy = await session.get(SanctionsListCopy, UK)
            known_etag = copy.etag if copy else None
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory(prefix="uk-sanctions-") as folder:
            path = Path(folder) / "list.csv"
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                etag = await _download(client, known_etag, path)
            found = await asyncio.to_thread(read_uk_list, path) if etag is not None else None
        async with async_session() as session:
            if found:
                ships = await store_uk_list(session, found, etag, now)
                logger.info(f"UK sanctions list of {found.list_date}: {ships} ships with an IMO number, of {len(found.ships)}")
            else:
                (await session.get(SanctionsListCopy, UK)).checked_at = now
            await session.commit()
        # Also without a new file: a ship's IMO number can become known after its meeting
        async with async_session() as session:
            marked = await mark_earlier_meetings(session)
            await session.commit()
        if marked:
            logger.info(f"{marked} earlier ship-to-ship events are now marked as involving a ship on the UK list")
        return found is not None
