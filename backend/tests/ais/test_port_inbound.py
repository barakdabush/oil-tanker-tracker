"""The count of ships on their way to a port."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql

from app.services import port_inbound
from app.services.port_inbound import record_inbound_counts

BUSY, EMPTY, NOT_HEARD = 1, 2, 3


async def test_0_ships_coming_is_not_stored_for_a_port_that_we_do_not_hear(monkeypatch):
    silent = AsyncMock(return_value={NOT_HEARD})
    monkeypatch.setattr(port_inbound, "silent_ports_now", silent)
    counts, ports = MagicMock(), MagicMock()
    counts.all.return_value = [(BUSY, 4)]
    ports.scalars.return_value.all.return_value = [BUSY, EMPTY, NOT_HEARD]
    db = AsyncMock()
    db.execute.side_effect = [counts, ports, None, None]

    assert await record_inbound_counts(db, datetime(2026, 12, 27, 12, tzinfo=timezone.utc)) == 2
    assert silent.call_args.args[1] == {EMPTY, NOT_HEARD}
    stored = db.execute.call_args_list[-1].args[0].compile(dialect=postgresql.dialect()).params
    assert [stored[f"port_id_m{n}"] for n in range(2)] == [BUSY, EMPTY]
    assert [stored[f"inbound_count_m{n}"] for n in range(2)] == [4, 0]
    assert "port_id_m2" not in stored
