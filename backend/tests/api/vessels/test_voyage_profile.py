from datetime import datetime, timezone
from types import SimpleNamespace as N

from app.services.voyage_profile import PortGeometry, build_profile

PORT = PortGeometry(id=1, name="Fujairah", lat=25.12, lon=56.36)


def _pos(lat, lon):
    return N(time=datetime(2026, 1, 1, tzinfo=timezone.utc), latitude=lat, longitude=lon, speed=1.0, draft=10.0)


def test_states_derived_from_distance_to_port():
    rows = build_profile([_pos(25.12, 56.36), _pos(25.3, 56.4), _pos(26.5, 56.5), _pos(10, 60)], [PORT], 25.12, 56.36)
    assert [r["state"] for r in rows] == ["at_port", "anchorage", "in_transit", "in_transit"]
    assert rows[0]["port_name"] == "Fujairah"
    assert rows[0]["distance_to_dest_nm"] == 0.0


def test_approaching_when_close_to_destination_but_outside_port_zones():
    far_port = PortGeometry(id=2, name="Other", lat=0.0, lon=0.0)
    rows = build_profile([_pos(25.9, 56.36)], [far_port], 25.12, 56.36)
    assert rows[0]["state"] == "approaching"


def test_no_destination_gives_null_distance():
    rows = build_profile([_pos(10, 60)], [PORT], None, None)
    assert rows[0]["distance_to_dest_nm"] is None and rows[0]["state"] == "in_transit"
