"""Port wait index (ML feature avg_port_wait_hours): median across ports, empty on thin coverage."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.port_wait_tracker import INDEX_MIN_PORTS, INDEX_WINDOW, port_wait_index_hours

DAY_END = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _session(ports, median_wait):
    result = SimpleNamespace(one=lambda: SimpleNamespace(ports=ports, median_wait=median_wait))
    return SimpleNamespace(execute=AsyncMock(return_value=result))


@pytest.mark.asyncio
async def test_index_is_empty_when_too_few_ports_qualify():
    assert await port_wait_index_hours(_session(INDEX_MIN_PORTS - 1, 6.0), DAY_END) is None
    assert await port_wait_index_hours(_session(0, None), DAY_END) is None


@pytest.mark.asyncio
async def test_index_is_the_median_across_ports_over_the_trailing_window():
    session = _session(INDEX_MIN_PORTS, 4.256)
    assert await port_wait_index_hours(session, DAY_END) == 4.26

    sql, params = session.execute.call_args[0]
    assert "PERCENTILE_CONT(0.5)" in str(sql) and "GROUP BY port_id" in str(sql)
    assert "arrival_known" in str(sql)
    assert params["window_start"] == DAY_END - INDEX_WINDOW and params["window_end"] == DAY_END
