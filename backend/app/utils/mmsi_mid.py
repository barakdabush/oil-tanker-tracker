"""ITU-R MMSI Maritime Identification Digit (MID), IMO checksum, and hull geometry helpers."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import BigInteger, ColumnElement, and_, func, literal_column, or_
from sqlalchemy.sql.elements import Grouping

# Standard ITU Table of Maritime Identification Digits (MIDs) -> ISO 3166-1 alpha-2 country code.
MID_TO_ISO2: dict[int, str] = {
    # 200-299: Europe & Mediterranean
    201: "AL",
    202: "AD",
    203: "AT",
    204: "PT",
    205: "BE",
    206: "BY",
    207: "BG",
    208: "VA",
    209: "CY",
    210: "CY",
    211: "DE",
    212: "CY",
    213: "GE",
    214: "MD",
    215: "MT",
    216: "AM",
    218: "DE",
    219: "DK",
    220: "DK",
    224: "ES",
    225: "ES",
    226: "FR",
    227: "FR",
    228: "FR",
    229: "MT",
    230: "FI",
    231: "FO",
    232: "GB",
    233: "GB",
    234: "GB",
    235: "GB",
    236: "GI",
    237: "GR",
    238: "HR",
    239: "GR",
    240: "GR",
    241: "GR",
    242: "MA",
    243: "HU",
    244: "NL",
    245: "NL",
    246: "NL",
    247: "IT",
    248: "MT",
    249: "MT",
    250: "IE",
    251: "IS",
    252: "LI",
    253: "LU",
    254: "MC",
    255: "PT",
    256: "MT",
    257: "NO",
    258: "NO",
    259: "NO",
    261: "PL",
    262: "ME",
    263: "PT",
    264: "RO",
    265: "SE",
    266: "SE",
    267: "SK",
    268: "SM",
    269: "CH",
    270: "CZ",
    271: "TR",
    272: "UA",
    273: "RU",
    274: "MK",
    275: "LV",
    276: "EE",
    277: "LT",
    278: "SI",
    279: "RS",
    # 300-399: North America & Caribbean
    301: "AI",
    303: "US",
    304: "AG",
    305: "AG",
    306: "CW",
    307: "AW",
    308: "BS",
    309: "BS",
    310: "BM",
    311: "BS",
    312: "BZ",
    314: "BB",
    316: "CA",
    319: "KY",
    321: "CR",
    323: "CU",
    325: "DM",
    327: "DO",
    329: "GP",
    330: "GD",
    331: "GL",
    332: "GT",
    334: "HN",
    336: "HT",
    338: "US",
    339: "JM",
    341: "KN",
    343: "LC",
    345: "MX",
    347: "MQ",
    348: "MS",
    350: "NI",
    351: "PA",
    352: "PA",
    353: "PA",
    354: "PA",
    355: "PA",
    356: "PA",
    357: "PA",
    358: "PR",
    359: "SV",
    361: "PM",
    362: "TT",
    364: "TC",
    366: "US",
    367: "US",
    368: "US",
    369: "US",
    370: "PA",
    371: "PA",
    372: "PA",
    373: "PA",
    374: "PA",
    375: "VC",
    376: "VC",
    377: "VC",
    378: "VG",
    379: "VI",
    # 400-499: Asia & Middle East
    401: "AF",
    403: "SA",
    405: "BD",
    408: "BH",
    410: "BT",
    412: "CN",
    413: "CN",
    414: "CN",
    416: "TW",
    417: "LK",
    419: "IN",
    422: "IR",
    423: "AZ",
    425: "IQ",
    428: "IL",
    431: "JP",
    432: "JP",
    434: "TM",
    436: "KZ",
    437: "UZ",
    438: "JO",
    440: "KR",
    441: "KR",
    443: "PS",
    445: "KP",
    447: "KW",
    450: "LB",
    451: "KG",
    453: "MO",
    455: "MV",
    457: "MN",
    459: "NP",
    461: "OM",
    463: "PK",
    466: "QA",
    468: "SY",
    470: "AE",
    471: "AE",
    472: "TJ",
    473: "YE",
    475: "YE",
    477: "HK",
    478: "BA",
    # 500-599: Oceania & Southeast Asia
    501: "TF",
    503: "AU",
    506: "MM",
    508: "BN",
    510: "FM",
    511: "PW",
    512: "NZ",
    514: "KH",
    515: "KH",
    516: "CX",
    518: "CK",
    520: "FJ",
    523: "CC",
    525: "ID",
    529: "KI",
    531: "LA",
    533: "MY",
    536: "MP",
    538: "MH",
    540: "NC",
    542: "NU",
    544: "NR",
    546: "PF",
    548: "PH",
    550: "TL",
    553: "PG",
    555: "PN",
    557: "SB",
    559: "AS",
    561: "WS",
    563: "SG",
    564: "SG",
    565: "SG",
    566: "SG",
    567: "TH",
    570: "TO",
    572: "TV",
    574: "VN",
    576: "VU",
    577: "VU",
    578: "WF",
    # 600-699: Africa
    601: "ZA",
    603: "AO",
    605: "DZ",
    607: "TF",
    608: "SH",
    609: "BI",
    610: "BJ",
    611: "BW",
    612: "CF",
    613: "CM",
    615: "CG",
    616: "KM",
    617: "CV",
    618: "TF",
    619: "CI",
    620: "KM",
    621: "DJ",
    622: "EG",
    624: "ET",
    625: "ER",
    626: "GA",
    627: "GH",
    629: "GM",
    630: "GW",
    631: "GQ",
    632: "GN",
    633: "BF",
    634: "KE",
    635: "TF",
    636: "LR",
    637: "LR",
    638: "SS",
    642: "LY",
    644: "LS",
    645: "MU",
    647: "MG",
    649: "ML",
    650: "MZ",
    654: "MR",
    655: "MW",
    656: "NE",
    657: "NG",
    659: "NA",
    660: "RE",
    661: "RW",
    662: "SD",
    663: "SN",
    664: "SC",
    665: "SH",
    666: "SO",
    667: "SL",
    668: "ST",
    669: "SZ",
    670: "TD",
    671: "TG",
    672: "TN",
    674: "TZ",
    675: "UG",
    676: "CD",
    677: "TZ",
    678: "ZM",
    679: "ZW",
    # 700-775: South America
    701: "AR",
    710: "BR",
    720: "BO",
    725: "CL",
    730: "CO",
    735: "EC",
    740: "FK",
    745: "GF",
    750: "GY",
    755: "PY",
    760: "PE",
    765: "SR",
    770: "UY",
    775: "VE",
}

HORMUZ_REGION_BOUNDS = (22.0, 48.0, 30.5, 62.0)  # (min_lat, min_lon, max_lat, max_lon)


def flag_from_mmsi(mmsi: Optional[int]) -> Optional[str]:
    """Return ISO 3166-1 alpha-2 country code decoded from an ITU ship MMSI MID, or None."""
    if not isinstance(mmsi, int) or isinstance(mmsi, bool):
        return None
    if not (200_000_000 <= mmsi <= 775_999_999):
        return None
    return MID_TO_ISO2.get(mmsi // 1_000_000)


def normalize_flag_code(flag: Optional[str]) -> Optional[str]:
    """Normalize a 2-letter alphabetic flag code to uppercase ISO2, or return None."""
    if not isinstance(flag, str):
        return None
    cleaned = flag.strip().upper()
    if len(cleaned) == 2 and cleaned.isalpha():
        return cleaned
    return None


def is_mmsi_flag_compatible(mmsi: Optional[int], flag: Optional[str]) -> bool:
    """Return True unless both MMSI MID and flag resolve to contradicting ISO2 codes."""
    mid_flag = flag_from_mmsi(mmsi)
    norm_flag = normalize_flag_code(flag)
    if mid_flag is None or norm_flag is None:
        return True
    return mid_flag == norm_flag


def is_valid_imo(imo: Optional[int]) -> bool:
    """Return True if *imo* is a valid 7-digit IMO ship number passing the official check digit.

    Ship IMO numbers run 5000000-9999999 and, for ships registered since the 9xxxxxx block
    filled up, 1000000-1999999. In our own fleet 846 of 850 IMOs starting with 1 pass the
    check digit (junk would pass ~10%), while 2xxxxxx-4xxxxxx values fail as junk should.
    """
    if not isinstance(imo, int) or isinstance(imo, bool):
        return False
    if not (1_000_000 <= imo <= 1_999_999 or 5_000_000 <= imo <= 9_999_999):
        return False
    digits_str = str(imo)
    if len(set(digits_str)) == 1 or imo == 1_234_567:
        return False
    digits = [int(ch) for ch in digits_str]
    checksum = sum((7 - idx) * digits[idx] for idx in range(6)) % 10
    return checksum == digits[6]


def read_imo(sent: Any) -> Any:
    """The IMO number a ship meant. Some ships add two zeros: 921525600 is 9215256.

    Only when the first seven digits pass the check digit. Any other number is returned as it was sent.
    """
    if isinstance(sent, int) and 100_000_000 <= sent <= 999_999_999 and sent % 100 == 0 and is_valid_imo(sent // 100):
        return sent // 100
    return sent


MIN_ASPECT_RATIO, MAX_ASPECT_RATIO = 3.6, 11.8  # Length / beam


def has_valid_imo(imo_column: Any) -> ColumnElement[bool]:
    """``is_valid_imo`` as an SQL condition. False, never NULL, for a missing number."""
    imo = func.coalesce(imo_column, 0)

    def whole_part(value: Any, divisor: int) -> ColumnElement:
        return value.op("/", return_type=BigInteger)(literal_column(str(divisor), BigInteger)).self_group()

    # The check digit is the last digit of the sum, and 123 counts like its last digit 3 there
    total = sum(whole_part(imo, 10 ** (6 - i)) * literal_column(str(7 - i), BigInteger) for i in range(6))
    rest = Grouping(total - imo)
    return and_(
        or_(imo.between(1_000_000, 1_999_999), imo.between(5_000_000, 9_999_999)),
        whole_part(rest, 10) * literal_column("10", BigInteger) == rest,
        imo.not_in((1_234_567, 5_555_555)),  # Placeholders that pass the check digit
    )


def is_plausible_tanker_aspect_ratio(
    length: Optional[float],
    beam: Optional[float],
) -> bool:
    """Return True if tanker length/beam geometry is plausible (or either is unknown)."""
    if length is None or beam is None or length <= 0 or beam <= 0:
        return True
    ratio = length / beam
    return MIN_ASPECT_RATIO <= ratio <= MAX_ASPECT_RATIO


def is_in_hormuz_region(lat: Optional[float], lon: Optional[float]) -> bool:
    """Return True if coordinates lie inside the Persian Gulf / Strait of Hormuz / Gulf of Oman box."""
    if lat is None or lon is None:
        return False
    min_lat, min_lon, max_lat, max_lon = HORMUZ_REGION_BOUNDS
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon
