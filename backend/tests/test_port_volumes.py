"""Daily loaded / discharged barrels per port from draft-change events."""

from datetime import date

from app.utils.port_volumes import (
    PortCargoEventRow,
    build_daily_port_volumes,
    summarize_port_volumes,
)

D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)


def test_series_is_zero_filled_and_sums_by_day_and_direction():
    events = [
        PortCargoEventRow(D1, "loading", 500_000),
        PortCargoEventRow(D1, "loading", 300_000),
        PortCargoEventRow(D1, "unloading", 100_000),
        PortCargoEventRow(D3, "unloading", None),  # unknown size still counts as an event
        PortCargoEventRow(date(2026, 11, 30), "loading", 9_999_999),  # outside the window
    ]
    series = build_daily_port_volumes(events, D1, D3, {D1: "ok", D2: "blind"})

    assert [r["date"] for r in series] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    day1, day2, day3 = series
    assert (day1["loaded_bbl"], day1["discharged_bbl"], day1["net_bbl"]) == (800_000, 100_000, 700_000)
    assert (day1["loading_events"], day1["discharge_events"]) == (2, 1)
    assert day2["loaded_bbl"] == 0 and day2["coverage"] == "blind"
    assert day3["discharge_events"] == 1 and day3["coverage"] == "unknown"


def test_summary_names_the_port_role():
    def series_with(loaded, discharged):
        events = [PortCargoEventRow(D1, "loading", loaded), PortCargoEventRow(D1, "unloading", discharged)]
        return build_daily_port_volumes(events, D1, D1, {})

    assert summarize_port_volumes(series_with(900, 100))["role"] == "export"
    assert summarize_port_volumes(series_with(100, 900))["role"] == "import"
    assert summarize_port_volumes(series_with(500, 500))["role"] == "mixed"
    assert summarize_port_volumes(build_daily_port_volumes([], D1, D2, {D2: "blind"})) == {
        "loaded_bbl": 0,
        "discharged_bbl": 0,
        "loading_events": 0,
        "discharge_events": 0,
        "calls_seen": 0,
        "role": "idle",
        "blind_days": 1,
    }


def test_external_days_are_converted_to_barrels_and_missing_days_stay_none():
    from app.utils.port_volumes import ExternalPortDay, attach_external_volumes

    series = build_daily_port_volumes([], D1, D2, {})
    out = attach_external_volumes(series, {D1: ExternalPortDay(3, 100.0, 1_000.0)}, barrels_per_tonne=7.0)

    assert (out[0]["ext_loaded_bbl"], out[0]["ext_discharged_bbl"], out[0]["ext_tanker_calls"]) == (7_000.0, 700.0, 3)
    assert out[1]["ext_loaded_bbl"] is None  # PortWatch publishes with a lag
    assert "ext_loaded_bbl" not in series[0]  # input left untouched


def test_comparison_uses_only_days_both_sources_cover_and_skips_blind_days():
    from app.utils.port_volumes import ExternalPortDay, attach_external_volumes, compare_with_external

    events = [
        PortCargoEventRow(D1, "loading", 800_000),
        PortCargoEventRow(D2, "loading", 5_000_000),  # blind day: left out
        PortCargoEventRow(D3, "loading", 400_000),  # no PortWatch row yet: left out
    ]
    series = build_daily_port_volumes(events, D1, D3, {D2: "blind"})
    ext = {D1: ExternalPortDay(2, 0.0, 1_000_000.0), D2: ExternalPortDay(1, 0.0, 1.0)}
    cmp = compare_with_external(attach_external_volumes(series, ext, barrels_per_tonne=1.0))

    assert (cmp["days"], cmp["from"], cmp["to"]) == (1, "2026-12-01", "2026-12-01")
    assert cmp["ours_loaded_bbl"] == 800_000 and cmp["ext_loaded_bbl"] == 1_000_000
    assert cmp["loaded_ratio"] == 0.8
    assert cmp["discharged_ratio"] is None  # nothing to divide by
    assert (cmp["ours_calls_seen"], cmp["ext_tanker_calls"]) == (1, 2)
    assert compare_with_external(series) is None


def test_portwatch_port_feature_parsing():
    from app.services.portwatch_port_fetcher import parse_portwatch_port_feature

    row = parse_portwatch_port_feature(
        {"portid": "port362", "portname": "Fujairah", "date": "2026-12-11",
         "portcalls_tanker": 5, "import_tanker": 49756, "export_tanker": None}
    )
    assert (row["portid"], row["date"], row["portcalls_tanker"]) == ("port362", date(2026, 12, 11), 5)
    assert (row["import_tanker_t"], row["export_tanker_t"]) == (49756.0, 0.0)
    assert parse_portwatch_port_feature({"portid": "port362", "portname": "Fujairah"}) is None


def test_comparison_starts_at_our_first_event_at_the_port():
    from app.utils.port_volumes import ExternalPortDay, attach_external_volumes, compare_with_external

    ext = {d: ExternalPortDay(1, 0.0, 100.0) for d in (D1, D2, D3)}
    late_start = build_daily_port_volumes([PortCargoEventRow(D2, "loading", 50)], D1, D3, {})
    cmp = compare_with_external(attach_external_volumes(late_start, ext, barrels_per_tonne=1.0))
    assert (cmp["from"], cmp["days"], cmp["ext_loaded_bbl"]) == ("2026-12-02", 2, 200.0)

    never_seen = build_daily_port_volumes([], D1, D3, {})
    cmp = compare_with_external(attach_external_volumes(never_seen, ext, barrels_per_tonne=1.0))
    assert (cmp["days"], cmp["loaded_ratio"]) == (3, 0.0)


def test_calls_seen_counts_calls_without_cargo_change_and_old_events():
    events = [PortCargoEventRow(D1, "loading", 100), PortCargoEventRow(D1, "unloading", 50)]
    # D1: two calls from port_calls (one of them showed no draft change) but two events from
    # before port calls were recorded would also count; D2: one call, no cargo change.
    series = build_daily_port_volumes(events, D1, D3, {}, call_days=[D2, D3, D3, date(2026, 11, 1)])
    assert [r["calls_seen"] for r in series] == [2, 1, 2]
    assert summarize_port_volumes(series)["calls_seen"] == 5


def test_comparison_starts_at_first_call_even_without_cargo_change():
    from app.utils.port_volumes import ExternalPortDay, attach_external_volumes, compare_with_external

    ext = {d: ExternalPortDay(1, 0.0, 100.0) for d in (D1, D2, D3)}
    series = build_daily_port_volumes([], D1, D3, {}, call_days=[D2])
    cmp = compare_with_external(attach_external_volumes(series, ext, barrels_per_tonne=1.0))
    assert (cmp["from"], cmp["ours_calls_seen"], cmp["loaded_ratio"]) == ("2026-12-02", 1, 0.0)


def test_days_before_the_port_was_tracked_are_blind():
    series = build_daily_port_volumes([], D1, D3, {D1: "ok", D2: "ok", D3: "partial"}, tracked_since=D2, port_tracking_known=True)
    assert [r["coverage"] for r in series] == ["blind", "ok", "partial"]

    never = build_daily_port_volumes([], D1, D3, {D1: "ok"}, tracked_since=None, port_tracking_known=True)
    assert all(r["coverage"] == "blind" for r in never)

    legacy = build_daily_port_volumes([], D1, D3, {D1: "ok"})  # callers that don't know port tracking
    assert legacy[0]["coverage"] == "ok"
