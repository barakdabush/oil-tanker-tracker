"""Ships around every limit of the barge rule, for comparing its SQL and Python forms."""

from itertools import product

from app.utils.port_zones import is_commercial_tanker

_LENGTHS = (None, 0, 12, 59.9, 60, 136, 136.1)
_BEAMS = (None, 0, 9, 12, 24, 24.1, 63)
# With the source. One without a source is our own estimate from the size
_DEADWEIGHTS = ((None, None), (0, None), (2999, "registry"), (3000, None), (7999, "registry"), (8000, "registry"), (8000, None))
# None, garbled ones seen live, wrong check digit, placeholders, and valid ones of both ranges
_IMOS = (None, 0, 20, 1310720, 9308066, 3000003, 1234567, 5555555, 903823200, 9308065, 1000019)
_MIDS = (244, 245, 205, 211, 218, 269, 253, 226, 228, 203, 243, 267, 270, 279, 206, 219, 243, 247, 431, 990)

_SIZES_AND_NUMBERS = [
    (length, beam, *deadweight, None, imo, None) for length, beam, deadweight, imo in product(_LENGTHS, _BEAMS, _DEADWEIGHTS, _IMOS)
]
# Every size and number with one country, and every country with a barge
COLUMNS = ("length", "beam", "dwt", "dwt_source", "callsign", "imo", "is_other_ship", "mmsi")
ALL_COMBINATIONS = [
    (*ship, _MIDS[i % len(_MIDS)] * 1_000_000 + 1000 + i) for i, ship in enumerate(_SIZES_AND_NUMBERS)
] + [(*ship, 244_500_000 + i) for i, ship in enumerate(_SIZES_AND_NUMBERS)] + [
    (110, 12, None, None, None, None, None, mid * 1_000_000 + rest) for mid in range(200, 800) for rest in (0, 999_999)
] + [
    (length, 32, None, None, None, imo, is_other_ship, 311_000_100 + i)
    for i, (length, imo, is_other_ship) in enumerate(product((None, 40, 183), (None, 9308065), (True, False, None)))
] + [
    (length, 63, *deadweight, callsign, imo, None, mid * 1_000_000 + 700_000 + i)
    for i, (length, deadweight, callsign, imo, mid) in enumerate(product(
        (None, 511), ((None, None), (9000, None), (9000, "registry")),
        (None, "", "OT5302", " OT5302 ", "OT530", "OT53021", "PCSF", "ot5302", "9V5302"), (None, 1280, 9308065), (205, 431),
    ))
]


def is_shown(length, beam, dwt, dwt_source, callsign, imo, is_other_ship, mmsi) -> bool:
    return is_commercial_tanker(length, beam, dwt, dwt_source=dwt_source, callsign=callsign, imo=imo, mmsi=mmsi, is_other_ship=is_other_ship)
