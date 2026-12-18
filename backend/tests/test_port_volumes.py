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
        "role": "idle",
        "blind_days": 1,
    }
