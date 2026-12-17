"""Import past news from the GDELT archive into a ``gdelt`` channel.

    python -m app.statements.backfill --channel gdelt_israel_politics --start 2021-05-01 --end 2021-06-01

Reads every 15-minute GDELT file in [start, end) for the channel's streams, newest first,
keeps the headlines that name an actor of its packs, then extracts statements from them.
Files already read are skipped, so the command can be stopped (Ctrl-C) and run again to
resume. In Docker: ``docker compose exec backend python -m app.statements.backfill ...``.

Volume: about 1.7 GB of downloads per day of archive for the en+he streams (nothing is
written to disk; only matching headlines are stored). One month takes roughly an hour.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import update

from app.database import async_session
from app.models.statements import StatementChannel
from app.statements.candidates import approved_extra
from app.statements.channels import load_channels
from app.statements.gdelt import (
    GDELT_BASE_URL,
    channel_filter,
    channel_streams,
    done_slots,
    download_file,
    file_slots,
    file_url,
    parse_gkg,
)
from app.statements.ingestor import BATCH_SIZE, StatementIngestor, store_items, sync_actors, sync_channels

logger = logging.getLogger("statements.backfill")
MAX_ATTEMPTS = 4


def _date(text: str) -> datetime:
    d = datetime.fromisoformat(text)
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


async def backfill(channel_key: str, start: datetime, end: datetime, workers: int = 4, extract: bool = True) -> dict:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.statements import StatementGdeltFile

    channels = load_channels()
    channel = next((c for c in channels if c.key == channel_key), None)
    if channel is None or channel.kind != "gdelt":
        raise SystemExit(f"No gdelt channel {channel_key!r} in channels.toml "
                         f"(gdelt channels: {[c.key for c in channels if c.kind == 'gdelt']})")
    async with async_session() as session:
        await sync_actors(session)
        await sync_channels(session, channels)
        await session.commit()

    async with async_session() as session:
        flt = channel_filter(channel, await approved_extra(session))
    base = channel.settings.get("base_url") or GDELT_BASE_URL
    todo: list[tuple] = []
    async with async_session() as session:
        for stream in channel_streams(channel):
            done = await done_slots(session, channel.key, stream, start, end)
            todo += [(slot, stream) for slot in file_slots(start, end) if slot not in done]
    todo.sort(key=lambda x: x[0], reverse=True)
    total = len(todo)
    stats = {"files": 0, "missing": 0, "failed": 0, "rows": 0, "kept": 0, "new_articles": 0, "bytes": 0}
    logger.info(f"{channel.key}: {total} file(s) to read for {start:%Y-%m-%d} .. {end:%Y-%m-%d}")
    queue: asyncio.Queue = asyncio.Queue()
    for item in todo:
        queue.put_nowait(item)
    t0 = time.monotonic()

    async def worker(client: httpx.AsyncClient):
        while True:
            try:
                slot, stream = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            data, err = None, None
            for attempt in range(MAX_ATTEMPTS):
                try:
                    data, err = await download_file(client, file_url(slot, stream, base)), None
                    break
                except (httpx.HTTPError, OSError) as e:
                    err = e
                    await asyncio.sleep(2 ** attempt * 3)
            if err is not None:
                stats["failed"] += 1  # not marked done: the next run retries it
                logger.warning(f"{slot:%Y-%m-%d %H:%M} {stream}: {type(err).__name__}: {err}")
                continue
            rows, items = (0, []) if data is None else await asyncio.to_thread(parse_gkg, data, stream, flt)
            async with async_session() as session:
                new = await store_items(session, channel, items)
                await session.execute(
                    pg_insert(StatementGdeltFile)
                    .values(channel_key=channel.key, stream=stream, file_ts=slot,
                            status="missing" if data is None else "ok", rows_read=rows, items_kept=len(items))
                    .on_conflict_do_nothing()
                )
                await session.commit()
            stats["files"] += 1
            stats["missing"] += data is None
            stats["rows"] += rows
            stats["kept"] += len(items)
            stats["new_articles"] += new
            stats["bytes"] += len(data or b"")
            if stats["files"] % 100 == 0:
                rate = stats["files"] / (time.monotonic() - t0)
                logger.info(
                    f"{stats['files']}/{total} files ({slot:%Y-%m-%d}), {stats['new_articles']} headlines kept, "
                    f"{stats['bytes'] / 1e9:.1f} GB read, ~{(total - stats['files']) / rate / 60:.0f} min left"
                )

    async with httpx.AsyncClient(headers={"User-Agent": "StatementsBot/1.0 (GDELT archive import)"}) as client:
        await asyncio.gather(*(worker(client) for _ in range(max(1, workers))))

    now = datetime.now(timezone.utc)
    async with async_session() as session:
        await session.execute(
            update(StatementChannel).where(StatementChannel.key == channel.key).values(
                last_status="ok" if not stats["failed"] else "error",
                last_error=None if not stats["failed"] else f"{stats['failed']} archive file(s) failed; run again to retry",
                last_item_count=stats["new_articles"],
                items_total=StatementChannel.items_total + stats["new_articles"], updated_at=now,
            )
        )
        await session.commit()

    if extract:
        ing, ext = StatementIngestor(), {"articles": 0, "statements": 0}
        while True:
            res = await ing._extract_batch(None)
            ext["articles"] += res["articles"]
            ext["statements"] += res["statements"]
            if res["articles"] < BATCH_SIZE:
                break
        stats["extracted_articles"], stats["statements"] = ext["articles"], ext["statements"]
    stats["minutes"] = round((time.monotonic() - t0) / 60, 1)
    return stats


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--channel", required=True, help="a kind = \"gdelt\" channel key from channels.toml")
    p.add_argument("--start", required=True, help="first day, YYYY-MM-DD (UTC)")
    p.add_argument("--end", required=True, help="day after the last day, YYYY-MM-DD (UTC)")
    p.add_argument("--workers", type=int, default=4, help="parallel downloads (default 4)")
    p.add_argument("--no-extract", action="store_true", help="only collect headlines; the worker extracts later")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per download otherwise
    start, end = _date(a.start), _date(a.end)
    if end <= start:
        raise SystemExit("--end must be after --start")
    print(asyncio.run(backfill(a.channel, start, end, a.workers, not a.no_extract)))


if __name__ == "__main__":
    main()
