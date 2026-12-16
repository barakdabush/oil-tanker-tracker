from app.utils.port_capacity import berth_utilization, derive_berth_capacity


def test_capacity_is_p95_of_history():
    days = list(range(1, 101))  # 1..100
    assert derive_berth_capacity(days) == 95


def test_capacity_none_without_enough_history():
    assert derive_berth_capacity([10, 12, 11]) is None


def test_capacity_none_when_port_always_empty():
    assert derive_berth_capacity([0] * 30) is None


def test_capacity_ignores_missing_values():
    assert derive_berth_capacity([None, 5, 6, 7, 8, 9, 10, 11]) == 11


def test_utilization_never_exceeds_100_and_flags_peak():
    pct, above = berth_utilization(198, 160)
    assert pct == 100.0 and above is True


def test_utilization_normal_case():
    assert berth_utilization(40, 160) == (25.0, False)


def test_utilization_unknown_without_capacity():
    assert berth_utilization(50, None) == (None, False)
    assert berth_utilization(50, 0) == (None, False)
