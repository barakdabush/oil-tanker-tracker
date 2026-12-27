"""The jobs that store passages, on a real PostgreSQL (skipped without one).

Here because it needs the database of this folder.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.services import passage_history, passage_monitor
from app.services.alert_measurements import measure_chokepoint_transits
from app.services.chokepoint_traffic import (
    get_chokepoint_history,
    get_chokepoint_statuses,
    get_chokepoint_traffic,
    load_counted_days,
)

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
        monkeypatch.setattr(passage_history, "async_session", sessions)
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


def _ready_for_history(cursor, monkeypatch, history_days=30):
    cursor.execute("INSERT INTO data_repairs (name, part, rows_changed) VALUES ('drafts_divided_by_10', 'finished', 0)")
    cursor.execute("UPDATE vessels SET own_full_draft = 14")
    monkeypatch.setattr(passage_history, "_PAUSE_S", 0)
    monkeypatch.setattr(passage_history, "busy_reason", lambda: None)
    monkeypatch.setattr(passage_history, "HISTORY_DAYS", history_days)


def _pass_dover_daily(cursor, days):
    """One tanker a day into the North Sea, at 06:00, with the hours before and after."""
    midnight = _NOW.replace(hour=0, minute=0, second=0)
    for age in range(1, days + 1):
        cursor.execute("INSERT INTO vessels (mmsi, name, ship_type, last_seen) VALUES (%s, 'B', 80, %s)", (100 + age, _NOW))
        for hour, lat, lon in ((4, 50.80, 1.10), (6, 50.95, 1.40), (8, 51.20, 1.75), (10, 51.40, 2.00)):
            cursor.execute(
                "INSERT INTO vessel_positions (mmsi, time, latitude, longitude) VALUES (%s, %s, %s, %s)",
                (100 + age, midnight - timedelta(days=age) + timedelta(hours=hour), lat, lon),
            )


def _passages_per_ship(cursor):
    cursor.execute("SELECT mmsi, count(*) FROM chokepoint_passages GROUP BY mmsi")
    return dict(cursor.fetchall())


def test_history_and_live_count_the_same_ship_once(db, monkeypatch):
    _fill(db)
    _ready_for_history(db, monkeypatch)

    async def work(_):
        await passage_monitor.PassageMonitor().scan(_NOW)
        return await passage_history.PassageHistory().count(), await passage_history.PassageHistory().count()

    assert _run(monkeypatch, work) == (True, True)
    assert _passages_per_ship(db) == {1: 1}


def test_history_starts_with_the_newest_days_and_goes_on_after_a_restart(db, monkeypatch):
    _fill(db)
    _pass_dover_daily(db, 25)
    _ready_for_history(db, monkeypatch)
    count_step, steps = passage_history._count_step, []

    async def stop_in_the_second_step(start, end):
        steps.append((start, end))
        if len(steps) == 2:
            raise RuntimeError("the worker is stopped by a deploy")
        return await count_step(start, end)

    monkeypatch.setattr(passage_history, "_count_step", stop_in_the_second_step)

    async def work(sessions):
        try:
            await passage_history.PassageHistory().count()
        except RuntimeError:
            pass
        async with sessions() as session:
            after_stop = await passage_history.counted_since(session)
        ships_after_stop = len(_passages_per_ship(db))
        await passage_history.PassageHistory().count()
        return after_stop, ships_after_stop

    after_stop, ships_after_stop = _run(monkeypatch, work)
    assert after_stop == steps[0][0] == _NOW.date() - timedelta(days=9)
    assert ships_after_stop == 10  # The ship of today and those of the 9 days before
    assert steps[2] == steps[1]  # The step that failed, and not the first one again
    assert [earlier[0] for earlier in steps[2:]][:-1] == [later[1] for later in steps[3:]]
    assert _passages_per_ship(db) == {1: 1, **{100 + age: 1 for age in range(1, 26)}}


def test_history_never_loads_all_positions_at_once(db, monkeypatch):
    """The server has little memory, and a step reads hundreds of thousands of positions."""
    _fill(db)
    _pass_dover_daily(db, 9)
    _ready_for_history(db, monkeypatch)
    monkeypatch.setattr(passage_history, "_ROWS_AT_A_TIME", 7)
    follow, sizes = passage_history._follow, []

    def record(tracker, rows):
        sizes.append(len(rows))
        return follow(tracker, rows)

    monkeypatch.setattr(passage_history, "_follow", record)

    async def work(_):
        await passage_history.PassageHistory().count()

    _run(monkeypatch, work)
    assert max(sizes) == 7 and len(_passages_per_ship(db)) == 10


def test_a_step_can_store_more_passages_than_fit_in_one_statement(db, monkeypatch):
    """PostgreSQL takes at most 32,767 values, so 4,095 passages of 8 values each."""
    _fill(db)
    ships = 4200
    db.execute("INSERT INTO vessels (mmsi, ship_type, last_seen) SELECT 1000 + n, 80, %s FROM generate_series(1, %s) n", (_NOW, ships))
    db.execute("INSERT INTO vessel_positions (mmsi, time, latitude, longitude) "
               "SELECT 1000 + n, time, latitude, longitude FROM vessel_positions, generate_series(1, %s) n WHERE mmsi = 1", (ships,))
    _ready_for_history(db, monkeypatch, history_days=5)

    async def work(_):
        await passage_history.PassageHistory().count()

    _run(monkeypatch, work)
    db.execute("SELECT count(*), count(DISTINCT mmsi) FROM chokepoint_passages")
    assert db.fetchone() == (ships + 1, ships + 1)


def test_river_barges_are_in_no_count(db, monkeypatch):
    """Not in the recount, not live, and not when a stored ship turns out to be one."""
    _fill(db)
    _pass_dover_daily(db, 9)
    _ready_for_history(db, monkeypatch)
    river_size = "length = 110, beam = 11.4, dwt = 2500"
    db.execute(f"UPDATE vessels SET {river_size} WHERE mmsi = 1")  # Not from a country with rivers, so it stays
    db.execute("INSERT INTO vessels (mmsi, ship_type, last_seen) VALUES (244000001, 80, %s)", (_NOW,))
    db.execute(f"UPDATE vessels SET {river_size} WHERE mmsi = 244000001")
    db.execute("INSERT INTO vessel_positions (mmsi, time, latitude, longitude) "
               "SELECT 244000001, time, latitude, longitude FROM vessel_positions WHERE mmsi = 1")

    async def passed_today(sessions):
        async with sessions() as session:
            return {c.name: c.gate_line_geojson and c.current_vessel_count for c in await get_chokepoint_statuses(session, 0)}

    async def work(sessions):
        await passage_monitor.PassageMonitor().scan(_NOW)
        await passage_history.PassageHistory().count()
        stored = _passages_per_ship(db)
        db.execute("INSERT INTO chokepoint_hearing_daily SELECT id, %s::date - n, 50 FROM chokepoints, generate_series(0, 8) n "
                   "ON CONFLICT (chokepoint_id, day) DO UPDATE SET tankers_heard = 50", (_NOW,))
        before = (await passed_today(sessions))["Dover Strait"]
        db.execute("INSERT INTO vessels (mmsi, ship_type, length, beam, dwt) VALUES (244000002, 80, 110, 11.4, 2500)")
        db.execute("UPDATE chokepoint_passages SET mmsi = 244000002 WHERE mmsi = 102")
        return stored, before, (await passed_today(sessions))["Dover Strait"]

    stored, before, after = _run(monkeypatch, work)
    assert 244000001 not in stored and len(stored) == 10
    assert (before, after) == (10, 9)


def test_strait_alerts_wait_for_the_recount(db, monkeypatch):
    """Half a recount looks like a sudden change of traffic."""
    _fill(db)
    _pass_dover_daily(db, 12)
    _ready_for_history(db, monkeypatch, history_days=4)

    async def measure(sessions):
        async with sessions() as session:
            return [m.target_name for m in await measure_chokepoint_transits(session, _NOW)]

    async def work(sessions):
        await passage_monitor.PassageMonitor().scan(_NOW)
        before = await measure(sessions)
        await passage_history.PassageHistory().count()
        halfway = await measure(sessions)
        db.execute("DELETE FROM data_repairs WHERE name = 'chokepoint_passages' AND part = 'finished'")
        monkeypatch.setattr(passage_history, "HISTORY_DAYS", 12)
        await passage_history.PassageHistory().count()
        return before, halfway, await measure(sessions)

    assert _run(monkeypatch, work) == ([], [], ["Dover Strait"])


def test_a_day_before_the_recount_is_unknown(db, monkeypatch):
    _fill(db)
    _ready_for_history(db, monkeypatch, history_days=4)
    today = _NOW.date()

    async def work(sessions):
        await passage_history.PassageHistory().count()
        db.execute(
            "INSERT INTO chokepoint_hearing_daily (chokepoint_id, day, tankers_heard) "
            "SELECT id, day::date, 50 FROM chokepoints, generate_series(%s, %s, interval '1 day') AS day "
            "ON CONFLICT (chokepoint_id, day) DO UPDATE SET tankers_heard = 50",
            (today - timedelta(days=12), today),
        )
        async with sessions() as session:
            return await load_counted_days(session, today - timedelta(days=12))

    for days in _run(monkeypatch, work).values():
        assert days == {today - timedelta(days=age) for age in range(1, 5)}


def test_a_day_with_ships_near_suez_is_no_zero_and_a_quiet_strait_keeps_its_ships(db, monkeypatch):
    """Dover here stands for Hormuz: few ships near the line, but one passed."""
    _fill(db)
    _ready_for_history(db, monkeypatch)

    async def work(sessions):
        await passage_monitor.PassageMonitor().scan(_NOW)
        await passage_history.PassageHistory().count()
        db.execute("UPDATE chokepoint_passages SET passed_at = passed_at - interval '1 day'")
        db.execute("UPDATE chokepoint_hearing_daily SET tankers_heard = 9 WHERE day = %s "
                   "AND chokepoint_id = (SELECT id FROM chokepoints WHERE name = 'Suez Canal')", (_NOW.date() - timedelta(days=2),))
        async with sessions() as session:
            traffic = {c.name: c for c in await get_chokepoint_traffic(session)}
            return traffic, await get_chokepoint_history(session, traffic["Suez Canal"].id, 14)

    traffic, suez_days = _run(monkeypatch, work)
    assert {day.inward for day in suez_days.days} == {None}
    assert traffic["Suez Canal"].own is None
    dover = traffic["Dover Strait"]
    assert (dover.hearing, dover.own.is_minimum, dover.own.per_day) == ("part", True, 0.1)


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
