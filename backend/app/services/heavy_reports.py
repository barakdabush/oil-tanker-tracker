"""Run slow calculations without freezing the API, and share one result between everyone who asks.

The API is one process on a small server. A slow calculation on its event loop stops every other
request, also ``/api/health``. Two tools:

* ``run_heavy`` moves pure calculation to the one thread of this process for such work. The event
  loop stays free, but Python still runs one thread at a time: other requests get slower meanwhile.
  Pass only plain, loaded values. A database session or a row that can still load is not safe there.
* ``SharedReports`` keeps finished reports for a while. Callers who ask for the same report while it
  is being made all wait for that one calculation.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace
from typing import Any, Generic, Optional, TypeVar
from weakref import WeakKeyDictionary

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session

Result = TypeVar("Result")

# One worker thread, so a calculation whose caller gave up still counts as the one that runs
_heavy_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="heavy")
_report_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


async def run_heavy(calculate: Callable[..., Result], *args, **kwargs) -> Result:
    """Run a slow function without database access in the heavy thread, after the ones already waiting."""
    return await asyncio.get_running_loop().run_in_executor(_heavy_thread, partial(calculate, *args, **kwargs))


def plain_rows(rows: list[Any]) -> list[SimpleNamespace]:
    """Copy database rows to plain objects with the same columns, safe to read in the heavy thread."""
    if not rows:
        return []
    columns = [attribute.key for attribute in inspect(type(rows[0])).column_attrs]
    return [SimpleNamespace(**{column: getattr(row, column) for column in columns}) for row in rows]


def _report_slot() -> asyncio.Lock:
    """One report at a time loads its rows: thousands of news events in memory are heavy too."""
    return _report_slots.setdefault(asyncio.get_running_loop(), asyncio.Lock())


class SharedReports(Generic[Result]):
    """Finished reports by key, for ``ttl_seconds`` each and at most ``max_entries`` of them."""

    def __init__(self, ttl_seconds: float, max_entries: int):
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._kept: OrderedDict[Hashable, tuple[float, Result]] = OrderedDict()
        self._running: dict[Hashable, asyncio.Task[tuple[float, Result]]] = {}

    async def get(self, key: Hashable, build: Callable[[AsyncSession], Awaitable[Result]]) -> Result:
        """Return the report for ``key``, built at most once at a time.

        ``build`` gets its own database session, because the request that asked first can end first.
        A caller that goes away does not stop the calculation. Do not call ``get`` inside ``build``:
        it would wait for itself. A failure, or None for "not available now", is not kept.
        """
        kept = self._kept.get(key)
        if kept is not None and time.monotonic() - kept[0] < self._ttl_seconds:
            self._kept.move_to_end(key)
            return kept[1]
        task = self._running.get(key)
        if task is None:
            task = asyncio.create_task(self._build(build))
            self._running[key] = task
            task.add_done_callback(partial(self._finish, key))
        return (await asyncio.shield(task))[1]

    def clear(self) -> None:
        """Forget every report. One that is being made now still reaches its callers, but is not kept."""
        self._kept.clear()
        self._running.clear()

    @staticmethod
    async def _build(build: Callable[[AsyncSession], Awaitable[Result]]) -> tuple[float, Result]:
        async with _report_slot(), async_session() as db:
            loaded_at = time.monotonic()  # The age of a report counts from when its data was read
            return loaded_at, await build(db)

    def _finish(self, key: Hashable, task: asyncio.Task[tuple[float, Result]]) -> None:
        still_wanted = self._running.get(key) is task
        if still_wanted:
            del self._running[key]
        # Reading the exception also stops a warning when every caller has gone
        if task.cancelled() or task.exception() is not None or not still_wanted:
            return
        entry: Optional[tuple[float, Result]] = task.result()
        if entry[1] is None:
            return
        self._kept[key] = entry
        self._kept.move_to_end(key)
        while len(self._kept) > self._max_entries:
            self._kept.popitem(last=False)
