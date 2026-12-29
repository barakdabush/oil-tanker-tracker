"""The fleet numbers of the dashboard on a real PostgreSQL."""

import pytest

from app.api.analytics import get_dashboard, get_fleet_status
from app.schemas import FleetStatus
from tests.data_checks.cases import ship

GROUPS = FleetStatus.model_fields.keys() - {"total_vessels", "loaded", "ballast"}


def _gap(mmsi: int, status: str, reason: str, hours: float = 30) -> str:
    return (
        "INSERT INTO ais_gaps (id, mmsi, gap_start, status, silence_reason, spoofing_suspected) "
        f"VALUES (gen_random_uuid(), {mmsi}, now() - interval '{hours} hours', '{status}', '{reason}', false)"
    )


def _silent(mmsi: int, hours: float = 30, **columns) -> str:
    return ship(mmsi, last_seen=f"now() - interval '{hours} hours'", **columns)


@pytest.fixture
def groups(session):
    async def counted() -> dict[str, int]:
        fleet = (await get_fleet_status(db=session)).model_dump()
        assert sum(fleet[group] for group in GROUPS) == fleet["total_vessels"]
        return {group: fleet[group] for group in GROUPS if fleet[group]}

    return counted


async def test_every_ship_is_in_one_group(db, groups):
    states = (
        "in_transit_laden", "in_transit_ballast", "in_transit_unknown", "at_port", "anchored_waiting",
        "idle_drifting", "floating_storage", "sts_transfer", "dark", "out_of_range",
    )
    for number, state in enumerate(states):
        db.execute(ship(311000001 + number, operational_state=f"'{state}'", last_speed=0))
    db.execute(ship(311000020, last_speed=12))  # Never classified: a speed alone does not make it sail
    assert await groups() == {"in_transit": 3, "at_port": 1, "waiting": 1, "stopped_at_sea": 3, "state_unknown": 3}


async def test_a_silent_ship_does_not_sail_and_is_not_at_port(db, groups):
    """Its state stays as it was when the classifier stopped to look at it."""
    db.execute(_silent(311000001, hours=24 * 60, operational_state="'in_transit_laden'", last_speed=14))
    db.execute(_silent(311000002, hours=24 * 60, operational_state="'at_port'", last_speed=0))
    db.execute(ship(311000003, last_seen="NULL"))
    db.execute(_silent(311000004, operational_state="'in_transit_laden'", last_speed=14))
    db.execute(_gap(311000004, "out_of_coverage", "sailed_out_of_coverage"))
    assert await groups() == {"silent_not_judged": 3, "out_of_range": 1}


async def test_a_ship_with_two_open_gaps_counts_once(db, groups):
    db.execute(_silent(311000001))
    db.execute(_gap(311000001, "out_of_coverage", "sailed_out_of_coverage", hours=90))
    db.execute(_gap(311000001, "dark", "silent_inside_coverage"))
    assert await groups() == {"currently_dark": 1}


async def test_a_ship_that_is_heard_again_is_not_dark(db, groups):
    """The gap stays open until the next run of the detector."""
    db.execute(ship(311000001, operational_state="'in_transit_laden'"))
    db.execute(_gap(311000001, "dark", "silent_inside_coverage"))
    assert await groups() == {"in_transit": 1}
