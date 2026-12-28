"""Which loadings count as US crude exports, through the endpoint, on a real database."""

from app.api.data_quality import get_us_crude_export_check
from app.services.oil_fundamentals_fetcher import OilFundamentalsFetcher

_SHIPS = {
    311000001: ("crude", 274, "loading", "Houston"),  # counts
    311000002: (None, 250, "loading", "Houston"),  # large, type unknown: possibly
    311000003: ("product", 250, "loading", "Houston"),
    311000004: (None, 183, "loading", "Houston"),  # too small for crude
    366000005: ("crude", 274, "loading", "Houston"),  # US ship: between US ports
    311000006: ("crude", 274, "unloading", "Houston"),
    311000007: ("crude", 274, "loading", "Rotterdam"),
}


async def test_only_foreign_crude_tankers_loading_in_the_us_count(db, session, monkeypatch):
    db.execute("INSERT INTO data_repairs (name, part, rows_changed) VALUES ('drafts_divided_by_10', 'finished', 1)")
    db.execute("INSERT INTO ports (name, country, latitude, longitude) VALUES ('Houston', 'USA', 29.7, -95.2), ('Rotterdam', 'Netherlands', 51.9, 4.1)")
    db.execute("INSERT INTO data_coverage_daily (stat_date, status, positions_count, distinct_vessels, active_hours, port_stats_ports) SELECT d, 'ok', 1, 1, 24, 0 FROM generate_series('2026-12-12'::date, '2026-12-18', '1 day') d")
    for mmsi, (kind, length, event, port) in _SHIPS.items():
        db.execute("INSERT INTO vessels (mmsi, length, beam, tanker_type, last_seen) VALUES (%s, %s, 44, %s, now())", (mmsi, length, kind))
        db.execute(
            "INSERT INTO cargo_events (id, mmsi, port_id, event_type, departure_time, estimated_volume_barrels) "
            "SELECT gen_random_uuid(), %s, id, %s, '2026-12-18T23:00Z', 700000 FROM ports WHERE name = %s", (mmsi, event, port),
        )
    db.execute("""
        INSERT INTO port_calls (id, mmsi, port_id, arrival_time, berth_start, departure_time, outcome)
        SELECT gen_random_uuid(), 311000001, id, day - interval '1 day', day, day, outcome FROM ports,
            (VALUES ('2026-12-10T00:00Z'::timestamptz, 'no_change'), ('2026-12-15T00:00Z', 'no_draft')) AS c(day, outcome)
        WHERE name = 'Houston'
    """)

    async def official(self, client, series, start_date):
        from datetime import date
        return {date(2026, 12, 18): 200.0} if series == "WCREXUS2" else {}

    async def no_positions(self, client, days):
        return {}

    monkeypatch.setattr(OilFundamentalsFetcher, "_fetch_eia_series", official)
    monkeypatch.setattr(OilFundamentalsFetcher, "_fetch_cftc_cot", no_positions)
    monkeypatch.setattr("app.services.oil_fundamentals_fetcher.async_session", lambda: session)
    await OilFundamentalsFetcher().fetch_and_store(days=90)
    check = await get_us_crude_export_check(session)

    week = check.weeks[0]
    assert (week.ours_kbd, week.ours_possible_kbd, week.loadings, week.unmeasured_calls) == (100, 200, 1, 1)
    assert (check.share_pct, check.share_possible_pct) == (50, 100)


async def test_without_an_official_figure_there_is_nothing_to_compare(db, session):
    check = await get_us_crude_export_check(session)

    assert check.weeks == [] and check.share_pct is None
