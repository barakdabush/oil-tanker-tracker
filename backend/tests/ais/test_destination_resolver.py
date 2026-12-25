"""Unit tests for the multi-stage AIS destination resolver."""

import pytest

from app.services.destination_resolver import DestinationResolver, get_destination_resolver


@pytest.fixture(scope="module")
def resolver() -> DestinationResolver:
    return get_destination_resolver()


def test_dataset_loaded(resolver: DestinationResolver):
    assert resolver.port_count >= 10000


@pytest.mark.parametrize(
    "raw,expected_locode",
    [
        ("NLRTM", "NLRTM"),
        ("NL RTM", "NLRTM"),
        ("USHOU", "USHOU"),
        ("US HOU", "USHOU"),
        ("BEANR", "BEANR"),
        ("BE ANR", "BEANR"),
        ("SGSIN", "SGSIN"),
        ("SG SIN", "SGSIN"),
        ("AEFJR", "AEFJR"),
        ("AE FJR", "AEFJR"),
        ("EGPSD", "EGPSD"),
        ("EG PSD", "EGPSD"),
        ("OMSOH", "OMSOH"),
        ("OM SOH", "OMSOH"),
        ("PACTB", "PACTB"),
        ("PABLB", "PABLB"),
        ("GIGIB", "GIGIB"),
        ("ESHUV", "ESHUV"),
        ("ESALG", "ESALG"),
        ("GRPIR", "GRPIR"),
        ("TRALI", "TRALI"),
        ("USCRP", "USCRP"),
    ],
)
def test_unlocode_resolution(resolver: DestinationResolver, raw: str, expected_locode: str):
    res = resolver.resolve(raw)
    assert res.port is not None, f"Failed to resolve {raw}"
    assert res.port.locode == expected_locode


@pytest.mark.parametrize(
    "raw,expected_locode",
    [
        ("ROTTERDAM 3E PETROHA", "NLRTM"),
        ("ROTTERDAM BOTLEK  BO", "NLRTM"),
        ("ANTWERPEN 6E HAVENDO", "BEANR"),
        ("ANTWERPEN KANAALDOK", "BEANR"),
        ("AMSTERDAM JAN VAN RI", "NLAMS"),
        ("VOPAK CHEMIEHAVEN R", "NLRTM"),
        ("SHINAS OMAN", "OM_SHI"),
        ("OM MAF", "OM_MAF"),
        ("AEPB", "SG_AEPB"),
        ("AEPB/C", "SG_AEPB"),
        ("AEBA", "SG_AEBA"),
        ("EOPL", "SG_EOPL"),
        ("SG-PEBGC", "SG_PEBGC"),
        ("KHORFAKKAN", "AEKLF"),
        ("HONGKONG", "HKHKG"),
        ("CN NGB>SG SIN", "SGSIN"),
        ("AEFJR -> NLRTM", "NLRTM"),
    ],
)
def test_berth_alias_and_multileg_resolution(resolver: DestinationResolver, raw: str, expected_locode: str):
    res = resolver.resolve(raw)
    assert res.port is not None, f"Failed to resolve {raw}"
    assert res.port.locode == expected_locode


@pytest.mark.parametrize(
    "raw",
    ["FOR ORDERS", "FOR ORDER", "OPEN SEA FOR ORDERS", "TBA", "TBN", "BUNKERING", "SEA TRIAL", "UNKNOWN"],
)
def test_for_orders_filter(resolver: DestinationResolver, raw: str):
    res = resolver.resolve(raw)
    assert res.port is None
    assert res.match_method == "for_orders"


@pytest.mark.parametrize(
    "raw, expected_locode",
    [
        ("KFK", "AEKLF"),
        ("KFK OPL", "AEKLF"),
        ("KFK,UAE", "AEKLF"),
        ("KHAWR FAKKAN", "AEKLF"),
        ("AEHAM", "AE_HAM"),
        ("AE FUJ", "AEFJR"),
        ("SINHAS", "OM_SHI"),
        ("SHINASOMAN", "OM_SHI"),
        ("SGP", "SGSIN"),
        # existing explicit anchorage alias must not be flattened by noise stripping
        ("FUJAIRAH ANCH", "AE_FJR_ANCH"),
    ],
)
def test_gulf_of_oman_shorthand_and_noise_suffix(resolver: DestinationResolver, raw: str, expected_locode: str):
    res = resolver.resolve(raw)
    assert res.port is not None, f"Failed to resolve {raw}"
    assert res.port.locode == expected_locode


@pytest.mark.parametrize("raw", ["NLRTM>NGESC", "BE ANR > ES SVQ", "EGSUZ>RUMMK FOR ORDE", "SGSIN=>BNMUA", "IT GOA > OPL MALTA"])
def test_an_unknown_last_stop_is_not_the_port_of_departure(resolver, raw):
    assert resolver.resolve(raw).port is None


@pytest.mark.parametrize("raw, code", [
    ("NGESC>NLRTM", "NLRTM"), (">JP HKT OFF/WA", "JPHKT"), ("SOHAR/CHINAOWNEDCREW", "OMSOH"), ("SEMMA VIA NOK", "SEMMA"),
    ("AEPB/C", "SG_AEPB"), ("ISTANBUL/TR", "TRIST"), ("KFK/OPL", "AEKLF"), ("US HOU /EXXON BAY 1", "USHOU"),
    (">JP TXD/OFF", "JPTXD"), ("PLGDN=>NLRTM VIA NOK", "NLRTM"),
])
def test_other_forms_keep_their_port(resolver, raw, code):
    assert resolver.resolve(raw).port.locode == code
