from datetime import datetime, timedelta, timezone

from app.services.cargo_inference import infer_cargo_from_hormuz_transit

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def test_outbound_is_laden():
    assert infer_cargo_from_hormuz_transit("eastbound", NOW - timedelta(days=2), now=NOW) == ("laden", "hormuz_outbound_transit")


def test_inbound_is_ballast():
    assert infer_cargo_from_hormuz_transit("Westbound", NOW - timedelta(days=2), now=NOW) == ("ballast", "hormuz_inbound_transit")


def test_old_transit_ignored():
    assert infer_cargo_from_hormuz_transit("eastbound", NOW - timedelta(days=30), now=NOW) is None


def test_unknown_direction_or_missing_time():
    assert infer_cargo_from_hormuz_transit("northbound", NOW, now=NOW) is None
    assert infer_cargo_from_hormuz_transit(None, NOW, now=NOW) is None
    assert infer_cargo_from_hormuz_transit("eastbound", None, now=NOW) is None
