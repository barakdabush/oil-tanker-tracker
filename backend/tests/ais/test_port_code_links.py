"""Which destination codes count for which of our ports."""

from types import SimpleNamespace

from app.services.destination_resolver import load_ports_from_file
from app.services.port_code_links import CODES_BY_PORT_NAME, PORTS_WITHOUT_A_CODE, find_links


def _port(port_id, name, latitude, longitude):
    return SimpleNamespace(id=port_id, name=name, latitude=latitude, longitude=longitude)


PORTS = [
    _port(25, "Rotterdam", 51.9, 4.48),
    _port(172, "Amsterdam", 52.41, 4.82),
    _port(11, "Sohar", 24.367, 56.748),
    _port(45, "Cayo Arcas", 20.217, -91.983),
    _port(47, "Ningbo-Zhoushan", 29.93, 121.85),
    _port(52, "Chiba", 35.57, 140.08),
    _port(12, "Bonny", 4.433, 7.167),
]


def test_codes_go_to_the_nearest_port_and_to_the_checked_exceptions():
    links = find_links(load_ports_from_file(), PORTS)
    assert links["NLRTM"] == 25
    assert links["NLAMS"] == 172  # This port was added after the codes and stayed without one
    assert (links["OMSOH"], links["MXCAT"], links["CNZOS"]) == (11, 45, 47)
    assert links["JPNAI"] is None
    assert links["USHOU"] is None
    linked = {port_id for port_id in links.values() if port_id}
    assert {port.name for port in PORTS if port.id not in linked} == {"Chiba", "Bonny"} <= set(PORTS_WITHOUT_A_CODE)


def test_the_exceptions_are_codes_of_the_dataset():
    codes = {record.locode for record in load_ports_from_file()}
    assert {code for names in CODES_BY_PORT_NAME.values() for code in names} <= codes


def test_a_closer_port_takes_the_code_and_a_farther_one_does_not():
    code = [SimpleNamespace(locode="XXAAA", latitude=69.0, longitude=33.0)]
    first, closer, farther = _port(1, "A", 69.05, 33.0), _port(2, "B", 69.01, 33.0), _port(3, "C", 69.1, 33.0)
    assert find_links(code, [first, farther]) == {"XXAAA": 1}
    assert find_links(code, [first, farther, closer]) == {"XXAAA": 2}
    # In the north a degree of longitude is short: this one is 12 km away
    assert find_links(code, [_port(4, "D", 69.0, 33.3)]) == {"XXAAA": 4}
