"""Sizes and IMO numbers around every limit of the barge rule, for comparing its SQL and Python forms."""

from itertools import product

from app.utils.port_zones import is_inland_tank_barge, is_small_barge_or_harbor_craft

_LENGTHS = (None, 0, 12, 59.9, 60, 110, 135, 135.1, 200)
_BEAMS = (None, 0, 9, 11.45, 11.5, 11.6, 12, 12.1, 63)
_DEADWEIGHTS = (None, 0, 2999, 3000, 7999, 8000)
# None, garbled ones seen live, wrong check digit, placeholders, and valid ones of both ranges
_IMOS = (None, 0, 1, 20, 1310720, 9308066, 3000003, 1234567, 5555555, 903823200, 9308065, 1000019)

ALL_COMBINATIONS = list(product(_LENGTHS, _BEAMS, _DEADWEIGHTS, _IMOS))


def is_shown(length, beam, dwt, imo) -> bool:
    return not is_small_barge_or_harbor_craft(length, dwt, beam) and not is_inland_tank_barge(length, beam, dwt, imo=imo)
