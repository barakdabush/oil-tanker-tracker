"""Unit tests for concrete port status classification, outlier separation, and worldwide summary."""

from app.utils.port_status import build_global_ports_summary, classify_port_status


def test_classify_port_status_uses_active_median_not_skewed_mean():
    """Singapore-like case: 12 parked >=7d ships pull mean to 36h, but active median is 10.7h -> normal/elevated, NOT congested."""
    res = classify_port_status(
        berthed_count=100,
        anchored_waiting_count=206,
        active_waiting_count=194,
        long_stay_count=12,
        active_median_wait_hours=10.7,
        median_wait_hours=10.7,
        avg_wait_hours=36.2,
        utilization_pct=100.0,
        history_days=20,
        baseline_days=7,
        prev_7d_median_waiting=185.0,
        dwt_known_waiting_count=4,
    )
    # 10.7h active median (< 12h) and +11% vs 7d (< 15%) -> busy terminal (elevated), NOT falsely congested
    assert res["status"] == "elevated"
    assert res["queue_delta_vs_7d"] == 21.0
    assert any("12 long-stay" in n for n in res["data_notes"])
    assert any("Mean wait (36.2h) skewed" in n for n in res["data_notes"])
    assert any("Not enough DWT data" in n for n in res["data_notes"])


def test_classify_port_status_congested_on_high_median_wait():
    res = classify_port_status(
        berthed_count=5,
        anchored_waiting_count=16,
        active_waiting_count=16,
        long_stay_count=0,
        active_median_wait_hours=44.2,
        median_wait_hours=44.2,
        avg_wait_hours=48.2,
        utilization_pct=95.5,
        history_days=5,
        baseline_days=4,
        prev_7d_median_waiting=14.0,
        dwt_known_waiting_count=0,
    )
    assert res["status"] == "congested"
    assert "44.2h median" in res["status_reason"]


def test_classify_port_status_congested_on_sharp_queue_surge():
    res = classify_port_status(
        berthed_count=201,
        anchored_waiting_count=34,
        active_waiting_count=34,
        long_stay_count=0,
        active_median_wait_hours=14.9,
        median_wait_hours=14.9,
        avg_wait_hours=22.2,
        utilization_pct=90.0,
        history_days=16,
        baseline_days=7,
        prev_7d_median_waiting=22.0,
        dwt_known_waiting_count=1,
    )
    assert res["status"] == "congested"
    assert "+55%" in res["status_reason"] or "+54%" in res["status_reason"]


def test_classify_port_status_low_data_and_insufficient_history():
    res = classify_port_status(
        berthed_count=0,
        anchored_waiting_count=1,
        active_waiting_count=1,
        long_stay_count=0,
        active_median_wait_hours=2.6,
        median_wait_hours=2.6,
        avg_wait_hours=2.6,
        utilization_pct=8.3,
        history_days=2,
        baseline_days=2,
        prev_7d_median_waiting=1.0,
        dwt_known_waiting_count=1,
    )
    assert res["status"] == "low_data"
    assert res["queue_delta_vs_7d"] is None
    assert any("Not enough history" in n for n in res["data_notes"])


def test_build_global_ports_summary_produces_verdict_regions_and_anomalies():
    ports = [
        {
            "port_id": 46,
            "name": "Singapore",
            "region": "Southeast Asia",
            "berthed_count": 100,
            "anchored_waiting_count": 206,
            "active_waiting_count": 194,
            "long_stay_count": 12,
            "total_count": 306,
            "active_median_wait_hours": 10.7,
            "avg_wait_hours": 36.2,
            "baseline_days": 7,
            "prev_7d_median_waiting": 185.0,
            "prev_7d_median_berthed": 92.0,
            "dwt_known_waiting_count": 4,
            "status": "elevated",
            "status_reason": "Busy terminal (100% of peak · 10.7h median wait)",
            "queue_delta_vs_7d": 21.0,
            "queue_delta_pct_vs_7d": 11.4,
        },
        {
            "port_id": 50,
            "name": "Le Havre",
            "region": "English Channel",
            "berthed_count": 5,
            "anchored_waiting_count": 16,
            "active_waiting_count": 16,
            "long_stay_count": 0,
            "total_count": 21,
            "active_median_wait_hours": 44.2,
            "avg_wait_hours": 48.2,
            "baseline_days": 3,
            "prev_7d_median_waiting": None,
            "prev_7d_median_berthed": None,
            "dwt_known_waiting_count": 0,
            "status": "congested",
            "status_reason": "High typical wait (44.2h median · 16 active in queue)",
            "queue_delta_vs_7d": None,
            "queue_delta_pct_vs_7d": None,
        },
    ]
    trend = [
        {"date": "2026-12-06", "berthed_count": 97, "anchored_waiting_count": 200, "active_ports_count": 2, "median_wait_hours": 12.0},
        {"date": "2026-12-07", "berthed_count": 105, "anchored_waiting_count": 222, "active_ports_count": 2, "median_wait_hours": 14.0},
    ]
    summary = build_global_ports_summary(ports, trend, global_active_median_wait_hours=11.5)
    assert summary["global_status"] == "elevated"
    assert summary["kpis"]["congested_count"] == 1
    assert summary["kpis"]["total_long_stay"] == 12
    assert summary["kpis"]["global_median_wait_hours"] == 11.5
    # Worldwide 7d delta only compares ports with >=4d baseline (Singapore only, not Le Havre)
    assert summary["kpis"]["comparable_ports_count"] == 1
    assert summary["kpis"]["waiting_delta_7d"] == 21.0
    assert len(summary["regions"]) == 2
    assert any(a["type"] == "bottleneck" and a["port_name"] == "Le Havre" for a in summary["anomalies"])
    assert any(a["type"] == "long_stay_outliers" and a["port_name"] == "Singapore" for a in summary["anomalies"])
    assert any(a["type"] == "data_gap" for a in summary["anomalies"])
