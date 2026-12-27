"""PortWatch data is read only when there is something new, on a real PostgreSQL."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.system import _build_system_health
from app.services import portwatch_fetcher, portwatch_port_fetcher

DAY = "2026-12-20"
STRAIT_ROW = {"portname": "Strait", "date": DAY, "n_total": 9, "n_tanker": 4}
PORT_ROW = {"portname": "Port", "date": DAY, "portcalls_tanker": 4, "import_tanker": 10, "export_tanker": 5}


@pytest.fixture(params=["straits", "ports"])
def source(request, db, session, monkeypatch):
    """(fetcher, table, what PortWatch says, the requests for rows)"""
    is_ports = request.param == "ports"
    module = portwatch_port_fetcher if is_ports else portwatch_fetcher
    says, asked = {"published": datetime.now(timezone.utc) - timedelta(days=5)}, []

    async def published_at(_client, _table):
        return says["published"]

    async def fetch_rows(_client, _table, portids, *_):
        asked.append(sorted(portids))
        if error := says.get("error"):
            raise error
        return [{**(PORT_ROW if is_ports else STRAIT_ROW), "portid": portid} for portid in portids]

    monkeypatch.setattr(module, "async_session", async_sessionmaker(session.bind, expire_on_commit=False))
    monkeypatch.setattr(module, "published_at", published_at)
    monkeypatch.setattr(module, "fetch_rows", fetch_rows)
    if is_ports:
        for n in (1, 2):
            db.execute("INSERT INTO ports (id, name, latitude, longitude, portwatch_portid) VALUES (%s, %s, 1, 1, %s)", (n, f"Port {n}", f"port{n}"))
        return module.PortWatchPortFetcher(), "portwatch_port_daily", says, asked
    return module.PortWatchFetcher(), "portwatch_chokepoint_daily", says, asked


async def test_rows_are_read_only_when_portwatch_changed_them(db, source):
    fetcher, table, says, asked = source
    stored = await fetcher.fetch_and_store()
    assert stored == len(asked[0]) > 1
    assert await fetcher.fetch_and_store() == 0 and len(asked) == 1  # As after every deploy

    says["published"] = datetime.now(timezone.utc) + timedelta(seconds=1)
    assert await fetcher.fetch_and_store() == stored and len(asked) == 2
    says["published"] = None  # It does not say, so ask
    assert await fetcher.fetch_and_store() == stored and len(asked) == 3


async def test_a_place_without_rows_or_a_backfill_is_always_read(db, source):
    fetcher, table, _, asked = source
    stored = await fetcher.fetch_and_store()
    db.execute(f"DELETE FROM {table} WHERE portid = %s", (asked[0][0],))
    assert await fetcher.fetch_and_store() == stored
    assert await fetcher.fetch_and_store(lookback_days=700) == stored
    assert len(asked) == 3


async def test_a_refusal_leaves_the_stored_rows_as_they_are(db, source):
    fetcher, table, says, _ = source
    await fetcher.fetch_and_store()
    db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")
    before = db.fetchall()
    says |= {"published": datetime.now(timezone.utc) + timedelta(seconds=1), "error": RuntimeError("busy")}
    with pytest.raises(RuntimeError):
        await fetcher.fetch_and_store()
    db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")
    assert db.fetchall() == before


@pytest.mark.parametrize("days_old, status", [(12, "healthy"), (20, "stale")])
async def test_the_system_page_looks_at_the_age_of_the_data(db, session, days_old, status):
    """We now store something once a week, so the time of our last fetch says nothing."""
    db.execute(
        "INSERT INTO portwatch_chokepoint_daily (portid, date, portname, n_total, n_tanker, n_cargo, n_container, updated_at) "
        "VALUES ('chokepoint1', CURRENT_DATE - %s, 'Suez Canal', 1, 1, 0, 0, NOW() - INTERVAL '5 days')",
        (days_old,),
    )
    pipelines = (await _build_system_health(db=session))["pipelines"]
    assert next(p["status"] for p in pipelines if p["name"] == "IMF PortWatch Transits") == status
