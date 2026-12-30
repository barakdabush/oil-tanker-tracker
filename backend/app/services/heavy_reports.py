"""Run slow calculations without freezing the API.

The API is one process on a small server. A slow calculation on its event loop stops every other
request, also ``/api/health``. ``run_heavy`` moves it to the one thread of this process for such work. The event
loop stays free, but Python still runs one thread at a time: other requests get slower meanwhile.
Pass only plain, loaded values. A database session or a row that can still load is not safe there.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace
from typing import Any, TypeVar

from sqlalchemy import inspect

Result = TypeVar("Result")

# One worker thread, so a calculation whose caller gave up still counts as the one that runs
_heavy_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="heavy")


async def run_heavy(calculate: Callable[..., Result], *args, **kwargs) -> Result:
    """Run a slow function without database access in the heavy thread, after the ones already waiting."""
    return await asyncio.get_running_loop().run_in_executor(_heavy_thread, partial(calculate, *args, **kwargs))


def plain_rows(rows: list[Any]) -> list[SimpleNamespace]:
    """Copy database rows to plain objects with the same columns, safe to read in the heavy thread."""
    if not rows:
        return []
    columns = [attribute.key for attribute in inspect(type(rows[0])).column_attrs]
    return [SimpleNamespace(**{column: getattr(row, column) for column in columns}) for row in rows]
