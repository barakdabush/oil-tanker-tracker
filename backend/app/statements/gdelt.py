"""GDELT news archive as a Statements channel (kind ``gdelt``).

GDELT (https://www.gdeltproject.org) publishes, every 15 minutes since 2015, one file per
stream listing the news articles it saw worldwide: link, outlet, time, headline, people and
places named. Files are downloaded whole (no search), read in memory and thrown away; only
headlines that name an actor of the channel's packs are kept as ``statement_articles``.

Streams:
- ``en``  English-language outlets (``YYYYMMDDHHMMSS.gkg.csv.zip``)
- ``he``  Hebrew outlets from GDELT's translated stream (``….translation.gkg.csv.zip``).
          Headlines stay in the original Hebrew; we keep rows whose source is Hebrew only.

Each processed file is recorded in ``statement_gdelt_files``, so the live channel and the
history import (``python -m app.statements.backfill``) never read a file twice and can stop
and resume at any point.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import httpx

from app.statements.catalog import HEBREW_RE, Catalog, get_catalog
from app.statements.discovery import find_titled_names, hebrew_verbs
from app.statements.channels import ChannelConfig, RawItem, register_kind
from app.statements.extractor import clean_text
from app.statements.extractor import find_actor_mentions

# Same files as http://data.gdeltproject.org, served from GDELT's public Cloud Storage bucket.
GDELT_BASE_URL = "https://storage.googleapis.com/data.gdeltproject.org/gdeltv2"
FILE_STEP = timedelta(minutes=15)
STREAMS = {"en": "gkg.csv.zip", "he": "translation.gkg.csv.zip"}
STREAM_SOURCE_LANG = {"he": "heb"}  # translated stream: keep only rows from this source language
LIVE_MAX_FILES = 8                 # per stream per run of the live channel (2 hours)
LIVE_START_LAG = timedelta(hours=1)
PUBLISH_LAG = timedelta(minutes=20)  # a file is complete ~15 min after its timestamp

# GKG 2.1 columns (tab separated)
_C_DATE, _C_COLLECTION, _C_SOURCE, _C_URL = 1, 2, 3, 4
_C_LOCATIONS, _C_TRANSLATION, _C_EXTRAS = 9, 25, 26
_TITLE_RE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
_SRCLC_RE = re.compile(r"srclc:(\w+)")

csv.field_size_limit(1 << 30)


def floor_slot(t: datetime) -> datetime:
    t = t.astimezone(timezone.utc).replace(second=0, microsecond=0)
    return t - timedelta(minutes=t.minute % 15)


def file_slots(start: datetime, end: datetime) -> list[datetime]:
    """15-minute file timestamps in [start, end), newest first."""
    out, t = [], floor_slot(end - timedelta(seconds=1))
    while t >= start:
        out.append(t)
        t -= FILE_STEP
    return out


def file_url(slot: datetime, stream: str, base: str = GDELT_BASE_URL) -> str:
    return f"{base}/{slot:%Y%m%d%H%M%S}.{STREAMS[stream]}"


@dataclass
class GdeltFilter:
    """What to keep from a file: headlines naming a known actor, from relevant outlets/places."""

    catalog: Catalog
    countries: frozenset[str] = frozenset()   # FIPS codes in GKG locations, e.g. IS (Israel)
    source_suffixes: tuple[str, ...] = ()     # outlets always kept, e.g. ".il"

    def place_ok(self, row: list[str]) -> bool:
        if not self.countries:
            return True
        if self.source_suffixes and row[_C_SOURCE].lower().endswith(self.source_suffixes):
            return True
        for loc in row[_C_LOCATIONS].split(";"):
            parts = loc.split("#")
            if len(parts) > 2 and parts[2] in self.countries:
                return True
        return False


_ATTRIBUTION_MARKS = re.compile(r"[:\"“”«»״]")
_GERSHAYIM = re.compile(r"(?<=[\u05d0-\u05ea])[\"״](?=[\u05d0-\u05ea])")  # ח"כ, צה"ל: not quotes


def may_hold_statement(title: str, catalog: Catalog) -> bool:
    """Names a known actor (or, in Hebrew, someone by title: "ח"כ X") and has a speech verb,
    a colon or a quote mark.

    Wider than the extractor on purpose: stored headlines can be re-read when the
    extractor or the packs improve, without downloading the archive again.
    """
    if not find_actor_mentions(title, catalog):
        # Hebrew: a politician not in the packs yet, named by title ("ח"כ שיקלי:"), is kept
        # so they can be proposed for approval.
        if not (HEBREW_RE.search(title) and find_titled_names(title, catalog, hebrew_verbs(catalog))):
            return False
    return bool(_ATTRIBUTION_MARKS.search(_GERSHAYIM.sub("", title))) or any(r.search(title) for r in catalog.verb_res.values())


def parse_gkg(data: bytes, stream: str, flt: GdeltFilter) -> tuple[int, list[RawItem]]:
    """Rows read and the items kept from one zipped GKG file."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        raw = zf.read(zf.namelist()[0])
    return parse_gkg_rows(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace")), delimiter="\t"), stream, flt)


def parse_gkg_rows(rows: Iterable[list[str]], stream: str, flt: GdeltFilter) -> tuple[int, list[RawItem]]:
    want_lang = STREAM_SOURCE_LANG.get(stream)
    n, out, seen = 0, [], set()
    for row in rows:
        n += 1
        if len(row) <= _C_EXTRAS or row[_C_COLLECTION] != "1":  # 1 = web article with a URL
            continue
        if want_lang:
            m = _SRCLC_RE.search(row[_C_TRANSLATION])
            if not m or m.group(1) != want_lang:
                continue
        url = row[_C_URL].strip()
        if not url.startswith("http") or url in seen or not flt.place_ok(row):
            continue
        m = _TITLE_RE.search(row[_C_EXTRAS])
        title = clean_text(m.group(1)) if m else ""
        if len(title) < 12 or not may_hold_statement(title, flt.catalog):
            continue
        try:
            published = datetime.strptime(row[_C_DATE], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        seen.add(url)
        out.append(RawItem(url=url, title=title, summary="", published_at=published, source_name=row[_C_SOURCE][:160]))
    return n, out


def channel_filter(channel: ChannelConfig, extra: tuple = ()) -> GdeltFilter:
    """``extra``: approved people (candidates.approved_extra), so their headlines are kept too."""
    return GdeltFilter(
        catalog=get_catalog(tuple(channel.domains), extra),
        countries=frozenset(channel.settings.get("countries") or ()),
        source_suffixes=tuple(s.lower() for s in channel.settings.get("source_suffixes") or ()),
    )


def channel_streams(channel: ChannelConfig) -> list[str]:
    streams = channel.settings.get("streams") or ["en"]
    bad = [s for s in streams if s not in STREAMS]
    if bad:
        raise ValueError(f"unknown GDELT stream(s) {bad}; known: {sorted(STREAMS)}")
    return list(streams)


async def download_file(client: httpx.AsyncClient, url: str) -> Optional[bytes]:
    """File bytes, or None when GDELT has no file for that slot (there are gaps)."""
    resp = await client.get(url, timeout=120.0)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.content


async def process_file(client, session, channel: ChannelConfig, flt: GdeltFilter, slot: datetime, stream: str) -> list[RawItem]:
    """Download, parse and mark one file done (in ``session``, committed by the caller)."""
    import asyncio

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.statements import StatementGdeltFile

    data = await download_file(client, file_url(slot, stream, channel.settings.get("base_url") or GDELT_BASE_URL))
    rows, items = (0, []) if data is None else await asyncio.to_thread(parse_gkg, data, stream, flt)
    await session.execute(
        pg_insert(StatementGdeltFile)
        .values(channel_key=channel.key, stream=stream, file_ts=slot, status="missing" if data is None else "ok",
                rows_read=rows, items_kept=len(items))
        .on_conflict_do_nothing()
    )
    return items


async def done_slots(session, channel_key: str, stream: str, start: datetime, end: datetime) -> set[datetime]:
    from sqlalchemy import select

    from app.models.statements import StatementGdeltFile

    res = await session.execute(
        select(StatementGdeltFile.file_ts).where(
            StatementGdeltFile.channel_key == channel_key,
            StatementGdeltFile.stream == stream,
            StatementGdeltFile.file_ts >= start,
            StatementGdeltFile.file_ts < end,
        )
    )
    return {t for (t,) in res.all()}


@register_kind("gdelt")
async def fetch_gdelt(channel: ChannelConfig, client: httpx.AsyncClient, session) -> list[RawItem]:
    """Live mode: the newest files not read yet (at most LIVE_MAX_FILES per stream per run)."""
    end = floor_slot(datetime.now(timezone.utc) - PUBLISH_LAG) + FILE_STEP
    start = end - max(LIVE_START_LAG, FILE_STEP * LIVE_MAX_FILES)
    from app.statements.candidates import approved_extra

    flt = channel_filter(channel, await approved_extra(session))
    items: list[RawItem] = []
    for stream in channel_streams(channel):
        done = await done_slots(session, channel.key, stream, start, end)
        todo = [s for s in file_slots(start, end) if s not in done][:LIVE_MAX_FILES]
        for slot in todo:
            items += await process_file(client, session, channel, flt, slot, stream)
    return items
