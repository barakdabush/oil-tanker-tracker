"""Remember every identity ships report, before duplicate handling drops any of it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models import VesselIdentity
from app.services.hormuz_now_ingestion import is_synthetic_mmsi
from app.utils.mmsi_mid import is_valid_imo

logger = logging.getLogger(__name__)

_REWRITE_AFTER = timedelta(hours=1)  # Ships repeat this message every few minutes
_ROWS_PER_INSERT = 1000

_Key = tuple[int, int, str]
_pending: dict[_Key, datetime] = {}
_written: dict[_Key, datetime] = {}


def note_identity(mmsi: int, imo: object, name: Optional[str], seen: datetime) -> None:
    """Queue one reported identity; repeats within the hour are skipped."""
    key = (mmsi, imo if is_valid_imo(imo) else 0, (name or "").strip()[:255])
    if is_synthetic_mmsi(mmsi) or not any(key[1:]):
        return
    if key not in _written or seen - _written[key] >= _REWRITE_AFTER:
        _pending[key] = seen


async def flush_identities(session_factory: Callable[[], object], now: datetime) -> int:
    """Write the queue. On failure it stays queued for the next call."""
    for key in [k for k, written in _written.items() if now - written >= _REWRITE_AFTER]:
        del _written[key]
    batch = dict(sorted(_pending.items()))
    rows = [
        {"mmsi": mmsi, "imo": imo, "name": name, "first_seen": seen, "last_seen": seen}
        for (mmsi, imo, name), seen in batch.items()
    ]
    if not rows:
        return 0
    try:
        async with session_factory() as session:
            for start in range(0, len(rows), _ROWS_PER_INSERT):
                insert = pg_insert(VesselIdentity).values(rows[start : start + _ROWS_PER_INSERT])
                newest = func.greatest(VesselIdentity.last_seen, insert.excluded.last_seen)
                await session.execute(
                    insert.on_conflict_do_update(index_elements=["mmsi", "imo", "name"], set_={"last_seen": newest})
                )
            await session.commit()
    except Exception as exc:
        logger.error(f"Could not save {len(rows)} ship identities: {exc}")
        return 0
    for key, seen in batch.items():
        _written[key] = seen
        if _pending.get(key) == seen:
            del _pending[key]
    return len(rows)
