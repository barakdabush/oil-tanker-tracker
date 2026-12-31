"""Inland barges on a real PostgreSQL: the rule itself, and the counts that must follow it."""

from datetime import datetime, timedelta, timezone

import psycopg2.extras

from app.api.alerts import list_dark_fleet
from app.api.analytics import get_dashboard, get_fleet_status
from app.api.global_oil_features import get_global_oil_snapshots
from app.api.ports import get_port_vessels
from app.models import Vessel
from app.services.data_checks.checks import _MAX_RIVER_CALLSIGNS, _as_sql
from app.utils.port_zones import BARGES_HIDDEN_SINCE_RULE, COMMERCIAL_TANKER_SQL_PREDICATE, SHOWN_SHIPS_RULE, commercial_tanker_filter
from tests.data_checks.barge_ships import ALL_COMBINATIONS, COLUMNS, is_shown
from tests.data_checks.cases import ship, snapshot
from tests.data_checks.test_checks_on_postgres import BY_NAME, run


def test_rule_is_the_same_in_postgresql_and_python(db):
    assert len({combination[-1] for combination in ALL_COMBINATIONS}) == len(ALL_COMBINATIONS)
    psycopg2.extras.execute_values(db, f"INSERT INTO vessels ({', '.join(COLUMNS)}) VALUES %s", ALL_COMBINATIONS)
    expected = {combination[-1] for combination in ALL_COMBINATIONS if is_shown(*combination)}
    for query in (
        f"SELECT mmsi FROM vessels WHERE {_as_sql(commercial_tanker_filter(Vessel))}",
        f"SELECT mmsi FROM vessels v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE}",
    ):
        db.execute(query)
        assert {row[0] for row in db.fetchall()} == expected


async def test_river_barges_are_found_by_their_call_sign(db):
    """In a sea port their place does not give them away."""
    for i in range(_MAX_RIVER_CALLSIGNS + 1):
        db.execute(ship(246000000 + i, dwt=9000, dwt_source="'registry'", callsign="'PH6149'", last_lat=51.9, last_lon=4.2))
    result = await run(BY_NAME["river_barges_shown"])
    assert (result["status"], result["bad_rows"]) == ("failed", _MAX_RIVER_CALLSIGNS + 1)


async def test_charts_mark_the_first_day_without_barges(db, session):
    """The day before the first snapshot of the new rule, as that day is counted again."""
    for days_ago in (3, 2, 1, 0):
        db.execute(snapshot(days_ago))
        db.execute(f"INSERT INTO oil_market_snapshots (snapshot_date, dark_vessels_count) VALUES (current_date - {days_ago}, 5)")
    today = datetime.now(timezone.utc).date()

    async def marked():
        rows = await get_global_oil_snapshots(days=30, db=session)
        return [row.snapshot_date for row in rows if row.is_first_day_without_barges]

    assert await marked() == []
    db.execute("UPDATE oil_on_water_snapshots SET detail = %s WHERE time::date >= current_date - 1", (f'{{"shown_ships_rule": {SHOWN_SHIPS_RULE}}}',))
    assert await marked() == [today - timedelta(days=2)]
    # A later version that moves no line does not move the mark
    db.execute("UPDATE oil_on_water_snapshots SET detail = %s WHERE time::date = current_date - 1", (f'{{"shown_ships_rule": {BARGES_HIDDEN_SINCE_RULE}}}',))
    assert await marked() == [today - timedelta(days=2)]
    db.execute("DELETE FROM oil_on_water_snapshots WHERE time::date < current_date - 1")  # No step left to mark
    assert await marked() == []


async def test_a_hidden_barge_is_not_dark_and_not_in_the_list_of_its_port(db, session):
    """Its open gap stays open for good, as the detector no longer looks at it."""
    db.execute("INSERT INTO ports (id, name, latitude, longitude) VALUES (1, 'Rotterdam', 51.9, 4.2)")
    in_port = {"length": 110, "beam": 12, "current_port_id": 1, "operational_state": "'at_port'", "last_speed": 0, "last_seen": "now() - interval '9 hours'"}
    db.execute(ship(244000001, **in_port))
    db.execute(ship(244000002, **in_port, imo=9308065))
    for mmsi, status in ((244000001, "dark"), (244000002, "dark"), (244000001, "out_of_coverage")):
        db.execute(
            "INSERT INTO ais_gaps (id, mmsi, gap_start, status, silence_reason, spoofing_suspected) "
            "VALUES (gen_random_uuid(), %s, now(), %s, 'silent_inside_coverage', false)",
            (mmsi, status),
        )

    port = await get_port_vessels(1, limit=100, db=session)
    assert (port["total"], [v["mmsi"] for v in port["vessels"]]) == (1, [244000002])
    assert [gap.mmsi for gap in await list_dark_fleet(status=None, limit=50, db=session)] == [244000002]
    fleet = await get_fleet_status(db=session)
    assert (fleet.total_vessels, fleet.currently_dark, fleet.out_of_range) == (1, 1, 0)
    assert (await get_dashboard(db=session)).fleet.currently_dark == 1
