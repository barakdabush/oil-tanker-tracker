"""Unit tests for vessel search recency window behavior."""

from app.api.vessels import _resolve_seen_within_hours


def test_resolve_seen_within_hours_defaults_to_6h_for_browsing():
    assert _resolve_seen_within_hours(None, None, None) == 6.0
    assert _resolve_seen_within_hours(None, "   ", None) == 6.0
    assert _resolve_seen_within_hours(None, None, "in_transit") == 6.0


def test_resolve_seen_within_hours_disables_cutoff_for_search_and_dark():
    assert _resolve_seen_within_hours(None, "INTAN GLORY", None) == 0.0
    assert _resolve_seen_within_hours(None, "352002032", None) == 0.0
    assert _resolve_seen_within_hours(None, None, "dark") == 0.0


def test_resolve_seen_within_hours_respects_explicit_override():
    assert _resolve_seen_within_hours(24.0, "INTAN GLORY", None) == 24.0
    assert _resolve_seen_within_hours(0.0, None, None) == 0.0
    assert _resolve_seen_within_hours(12.0, None, "dark") == 12.0
