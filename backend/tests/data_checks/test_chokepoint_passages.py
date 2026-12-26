"""The jobs that store passages, on a real PostgreSQL (skipped without one).

Here because it needs the database of this folder.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.services import passage_monitor
from app.services.chokepoint_traffic import get_chokepoint_history, get_chokepoint_traffic

_NOW = datetime.now(timezone.utc).replace(microsecond=0)
_TRACK = ((10, 50.80, 1.10), (8, 50.95, 1.40), (6, 51.20, 1.75), (4, 51.40, 2.00))  # hours ago, into the North Sea


def _fill(cursor):
    cursor.execute(
        "INSERT INTO chokepoints (name, passage_line, inward_label, outward_label, portwatch_id) VALUES "
        "('Dover Strait', ST_GeomFromText('LINESTRING(1.30 51.17, 1.66 50.84)', 4326), 'in', 'out', 'chokepoint9'), "
        "('Suez Canal', ST_GeomFromText('LINESTRING(32.05 30.70, 32.60 30.70)', 4326), 'in', 'out', 'chokepoint1')"
    )
    cursor.execute("INSERT INTO vessels (mmsi, name, ship_type, last_seen) VALUES (1, 'A', 80, %s)", (_NOW,))
    for hours, lat, lon in _TRACK:
        cursor.execute(
            "INSERT INTO vessel_positions (mmsi, time, latitude, longitude) VALUES (1, %s, %s, %s)",
            (_NOW - timedelta(hours=hours), lat, lon),
        )
    for age in range(6, 14):
        cursor.execute(
            "INSERT INTO portwatch_chokepoint_daily (portid, date, portname, n_total, n_tanker, n_cargo, n_container) "
            "VALUES ('chokepoint1', %s, 'Suez Canal', 20, 14, 0, 0)",
            ((_NOW - timedelta(days=age)).date(),),
        )


def _run(monkeypatch, work):
    async def with_sessions():
        engine = create_async_engine(settings.DATABASE_URL)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(passage_monitor, "async_session", sessions)
        try:
            return await work(sessions)
        finally:
            await engine.dispose()

    return asyncio.run(with_sessions())


def test_a_passage_is_stored_once_also_after_a_restart(db, monkeypatch):
    _fill(db)

    async def work(_):
        first = passage_monitor.PassageMonitor()
        return await first.scan(_NOW), await first.scan(_NOW), await passage_monitor.PassageMonitor().scan(_NOW)

    assert _run(monkeypatch, work) == (1, 0, 0)


def test_history_and_live_count_the_same_ship_once(db, monkeypatch):
    _fill(db)
    db.execute("INSERT INTO data_repairs (name, part, rows_changed) VALUES ('drafts_divided_by_10', 'finished', 0)")
    db.execute("UPDATE vessels SET own_full_draft = 14")
    monkeypatch.setattr(passage_monitor, "_PAUSE_S", 0)
    monkeypatch.setattr(passage_monitor, "busy_reason", lambda: None)
    monkeypatch.setattr(passage_monitor, "HISTORY_DAYS", 3)

    async def work(_):
        await passage_monitor.PassageMonitor().scan(_NOW)
        return await passage_monitor.PassageHistory()._add_history(), await passage_monitor.PassageHistory()._add_history()

    assert _run(monkeypatch, work) == (True, True)
    db.execute("SELECT count(*), bool_and(inward) FROM chokepoint_passages")
    assert db.fetchone() == (1, True)


def test_a_place_we_cannot_hear_has_no_own_count(db, monkeypatch):
    _fill(db)

    async def work(sessions):
        await passage_monitor.PassageMonitor().scan(_NOW)
        async with sessions() as session:
            traffic = {c.name: c for c in await get_chokepoint_traffic(session)}
            suez = traffic["Suez Canal"]
            return suez, await get_chokepoint_history(session, suez.id, 14)

    suez, history = _run(monkeypatch, work)
    assert (suez.hearing, suez.own, suez.portwatch.per_day) == ("none", None, 14.0)
    assert {day.inward for day in history.days} == {None}
