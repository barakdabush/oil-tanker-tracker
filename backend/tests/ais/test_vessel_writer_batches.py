from datetime import datetime, timezone

from sqlalchemy.dialects import postgresql

from app.services.vessel_writer import MAX_QUERY_ARGUMENTS, upsert_vessels_and_positions


class RecordingSession:
    def __init__(self):
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement.compile(dialect=postgresql.dialect()))


async def test_a_large_batch_is_split_to_fit_the_driver():
    now = datetime.now(timezone.utc)
    vessels = [{"mmsi": n, "name": "A", "last_lat": 1.0, "last_lon": 2.0, "last_seen": now} for n in range(5000)]
    positions = [{"mmsi": n, "time": now, "latitude": 1.0, "longitude": 2.0} for n in range(8000)]
    session = RecordingSession()

    counts = await upsert_vessels_and_positions(session, vessels, positions)

    assert counts == (5000, 8000)
    assert len(session.statements) > 2
    assert all(len(s.params) <= MAX_QUERY_ARGUMENTS for s in session.statements)
    for table, rows in (("vessels", 5000), ("vessel_positions", 8000)):
        sent = sum(
            sum(key.startswith("mmsi_m") for key in s.params)
            for s in session.statements
            if s.statement.table.name == table
        )
        assert sent == rows
