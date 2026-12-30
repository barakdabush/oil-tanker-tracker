"""Which ships the data quality tab counts, on a real database."""

from app.services.cargo_coverage import load_cargo_coverage


async def test_only_shown_tankers_heard_this_week_are_counted_once(db, session):
    db.execute("""
        INSERT INTO vessels (mmsi, length, beam, last_seen, superseded_by_mmsi) VALUES
        (311000001, 183, 32, now(), NULL),
        (311000002, 183, 32, now() - interval '8 days', NULL),
        (311000003, 183, 32, now(), 311000001),
        (311000004, 30, 8, now(), NULL)
    """)

    assert (await load_cargo_coverage(session)).total.ships == 1
