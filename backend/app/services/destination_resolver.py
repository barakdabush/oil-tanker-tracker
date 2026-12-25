"""Multi-stage AIS destination string resolver backed by global UN/LOCODE maritime ports.

Resolves messy AIS Type 5 Destination strings (e.g. ``"NL RTM"``, ``"BEANR"``,
``"ROTTERDAM 3E PETROHA"``, ``"CN NGB>SG SIN"``, ``"AEPB"``, ``"FOR ORDERS"``)
to structured maritime port records with coordinates and region metadata.
"""

from __future__ import annotations

import difflib
import gzip
import json
import logging
import math
import os
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schedule import UnlocodePort
from app.services.port_code_links import link_codes_to_ports
from app.utils.geo import haversine_km

logger = logging.getLogger(__name__)

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "unlocode_maritime_ports.json.gz"
# Codes that the dataset lacks, in the same format. Add only codes that were checked against the official list
ADDITIONS_FILE = DATA_FILE.with_name("unlocode_additions.json")
_SEED_BATCH = 1000

# Trailing noise tokens that are not part of the place name ("KFK OPL", "SHINAS OMAN",
# "FUJ ANCHORAGE"). Only stripped as a retry when the raw string did not resolve.
DESTINATION_NOISE_RE = re.compile(
    r"[\s,]+(OPL|O\s?P\s?L|ANCH(ORAGE)?|ANCHOR|UAE|OMAN|PORT|TERMINAL|OFFSHORE)$"
)

# Non-port / awaiting-orders patterns (must NOT be treated as delayed voyages)
NON_PORT_RE = re.compile(
    r"\b("
    r"FOR\s*ORDERS?|F/?O\b|AWAITING\s*ORDERS?|OPEN\s*SEA|ORDERS?\b|"
    r"T\.?B\.?A\.?|T\.?B\.?N\.?|TO\s*BE\s*ADVISED|NONE|UNKNOWN|N/?A|"
    r"BUNKERING|SEA\s*TRIAL|PATROL|FISHING|DRIFTING|WAIT(ING)?\s*ORDERS?|"
    r"CLASS|NO\s*DEST|XXX+|000+"
    r")\b",
    re.IGNORECASE,
)

# High-frequency oil tanker anchorage & terminal aliases -> canonical locode
EXACT_ALIASES: dict[str, str] = {
    # Singapore anchorages & terminals
    "AEPB": "SG_AEPB",
    "AEPB/C": "SG_AEPB",
    "AEPBC": "SG_AEPB",
    "AEBA": "SG_AEBA",
    "AEBB": "SG_AEBA",
    "AEW": "SG_AEW",
    "EOPL": "SG_EOPL",
    "EOPL SINGAPORE": "SG_EOPL",
    "WOPL": "SG_WOPL",
    "ASPP": "SG_ASPP",
    "SG PEBGC": "SG_PEBGC",
    "SGPEBGC": "SG_PEBGC",
    "PEBGC": "SG_PEBGC",
    "PEBGB": "SG_AEPB",
    "AEPC": "SG_AEPC",
    "AESPA": "SG_AESPA",
    "ARP": "SG_ARP",
    "SINGAPORE": "SGSIN",
    "SPORE": "SGSIN",
    "S PORE": "SGSIN",
    "SIN": "SGSIN",
    # Persian Gulf / Oman / UAE hubs
    "OM MAF": "OM_MAF",
    "OMMAF": "OM_MAF",
    "MINA AL FAHAL": "OM_MAF",
    "OM SHI": "OM_SHI",
    "OMSHI": "OM_SHI",
    "SHINAS": "OM_SHI",
    "SHINAS OMAN": "OM_SHI",
    "FUJAIRAH": "AEFJR",
    "FUJAIRAH ANCH": "AE_FJR_ANCH",
    "FUJAIRAH ANCHORAGE": "AE_FJR_ANCH",
    "FUJAIRAH OPL": "AE_FJR_ANCH",
    "KHORFAKKAN": "AEKLF",
    "KHOR FAKKAN": "AEKLF",
    "HAMRIYAH": "AE_HAM",
    "KHARG": "IR_KHG",
    "KHARG ISLAND": "IR_KHG",
    "JUAYMAH": "SA_JUA",
    "BASRA": "IQ_BOT",
    "BASRA OIL TERMINAL": "IQ_BOT",
    "RAS TANURA": "SARTA",
    "JEBEL ALI": "AEJEA",
    "SOHAR": "OMSOH",
    "DUQM": "OMDQM",
    "MINA AL AHMADI": "KWMAA",
    # Gulf of Oman / UAE east-coast anchorage shorthand seen in live Hormuz AIS
    "KFK": "AEKLF",
    "KFKN": "AEKLF",
    "KHK": "AEKLF",
    "AEKFK": "AEKLF",
    "KFK UAE": "AEKLF",
    "KFKUAE": "AEKLF",
    "KFKN UAE": "AEKLF",
    "KHORFAKAN": "AEKLF",
    "KHORFAKAN OPL": "AEKLF",
    "KHOR FAKKN": "AEKLF",
    "KHAWR FAKKAN": "AEKLF",
    "KHAWAR FAKKAN": "AEKLF",
    "AEHAM": "AE_HAM",
    "AE HAM": "AE_HAM",
    "AEFUJ": "AEFJR",
    "AE FUJ": "AEFJR",
    "FJR": "AEFJR",
    "FUJ": "AEFJR",
    "SHIOM": "OM_SHI",
    "OMSHN": "OM_SHI",
    "SINHAS": "OM_SHI",
    "SHINASOMAN": "OM_SHI",
    "SHJ": "AESHJ",
    "SHJ UAE": "AESHJ",
    "KHALIFA": "AEKHL",
    "MINA RASHID": "AEDXB",
    "AE DUBAI ANCHOR": "AEDXB",
    "SGP": "SGSIN",
    # Europe / Med / Americas / Asia common variants
    "ROTTERDAM": "NLRTM",
    "RTM": "NLRTM",
    "ANTWERPEN": "BEANR",
    "ANTWERP": "BEANR",
    "AMSTERDAM": "NLAMS",
    "FRANKFURT": "DEFRA",
    "FRANKFURT AM MAIN": "DEFRA",
    "FRANKFURT MAIN": "DEFRA",
    "GENT": "BEGNE",
    "GHENT BELGIUM": "BEGNE",
    "GENT BELGIUM": "BEGNE",
    "MANNHEIM": "DEMHG",
    "LUDWIGSHAFEN": "DELUH",
    "KARLSRUHE": "DEKAE",
    "DUISBURG": "DEDUI",
    "COLOGNE": "DECGN",
    "KOLN": "DECGN",
    "PORT SAID": "EGPSD",
    "SUEZ": "EGSUZ",
    "GIBRALTAR": "GIGIB",
    "HOUSTON": "USHOU",
    "CORPUS CHRISTI": "USCRP",
    "GALVESTON": "USGLS",
    "HONGKONG": "HKHKG",
    "HONG KONG": "HKHKG",
    "ISTANBUL": "TRIST",
    "BATAM": "IDBTH",
    "DUMAI": "IDDUM",
    "NINGBO": "CNNGB",
    "ZHOUSHAN": "CNZOS",
    "QINGDAO": "CNTAO",
    "SHANGHAI": "CNSHA",
    "PIRAEUS": "GRPIR",
    "ALGECIRAS": "ESALG",
    "HUELVA": "ESHUV",
    "CRISTOBAL": "PACTB",
    "BALBOA": "PABLB",
    "PANAMA": "PAPTY",
    "ALIAGA": "TRALI",
    "VOPAK CHEMIEHAVEN R": "NLRTM",
    "CHEMIEHAVEN": "NLRTM",
    "EUROPOORT": "NLRTM",
    "BOTLEK": "NLRTM",
    "PERNIS": "NLRTM",
    "MAASVLAKTE": "NLRTM",
}

REGION_CANONICAL_MAP: dict[str, str] = {
    "US Gulf": "US Gulf & Carib",
    "US Gulf / Carib": "US Gulf & Carib",
}


def normalize_region(region: Optional[str]) -> str:
    """Merge synonymous region labels such as US Gulf and US Gulf / Carib."""
    if not region:
        return "Other"
    cleaned = region.strip()
    return REGION_CANONICAL_MAP.get(cleaned, cleaned)


# Common port-name synonyms / local spellings -> normalized UN/LOCODE name
NAME_SYNONYMS: dict[str, str] = {
    "ANTWERPEN": "ANTWERP",
    "VLISSINGEN": "VLISSINGEN",
    "GOTHENBURG": "GOTEBORG",
    "KOBENHAVN": "COPENHAGEN",
    "LEGHORN": "LIVORNO",
    "NAPLES": "NAPOLI",
    "GENOA": "GENOVA",
    "VENICE": "VENEZIA",
    "MARSEILLES": "MARSEILLE",
    "LISBON": "LISBOA",
    "SEVILLE": "SEVILLA",
    "HONGKONG": "HONG KONG",
    "KHORFAKKAN": "KHOR AL FAKKAN",
    "PORTLAND": "PORTLAND",
}

# Patterns for extracting UN/LOCODEs
UNLOCODE_COMPACT_RE = re.compile(r"\b([A-Z]{2})[\s\-_/.]?([A-Z0-9]{3})\b")
PORT_CODE_START_RE = re.compile(r"([A-Z]{2})[\s\-_/.]?[A-Z0-9]{3}(?![A-Z0-9])")
ROUTE_SPLIT_RE = re.compile(r"\s*(?:->|=>|>|/|\\|\bTO\b|\bVIA\b)\s*", re.IGNORECASE)

# Major port bias: when multiple ports share a name (e.g. "Portland"), prefer major countries/hubs or nearest vessel
MAJOR_OIL_LOCODES = {
    "NLRTM", "BEANR", "NLAMS", "BEGNE", "DEFRA", "SGSIN", "AEFJR", "AEJEA", "AEKLF", "USHOU", "USCRP",
    "USGLS", "USBPT", "USLCH", "USMSY", "USNYC", "USLAX", "USLGB", "EGPSD", "EGSUZ",
    "GIGIB", "ESALG", "ESHUV", "ESBCN", "GRPIR", "TRIST", "TRALI", "PACTB", "PABLB",
    "CNNGB", "CNSHA", "CNTAO", "CNZOS", "CNDLC", "CNTXG", "HKHKG", "KRULS", "KRYOS",
    "JPTYO", "JPYOK", "JPCHB", "INJAI", "INMUN", "INSIK", "SARTA", "SAJUB", "SAYNB",
    "OMSOH", "KWMAA", "QARLF", "IDBTH", "IDDUM", "MYTPP", "MYPKG", "GBSOU", "GBFXT",
    "GBIMM", "GBMIL", "FRLEH", "FRFOS", "DEHAM", "DEWHV", "ITGOA", "ITTRS", "ITAOI",
    "BRSSZ", "BRRIO", "ZAPLZ", "ZADUR", "NGONN", "NGLOS",
}


@dataclass(frozen=True)
class PortRecord:
    locode: str
    name: str
    normalized_name: str
    country_code: str
    region: str
    latitude: float
    longitude: float
    is_anchorage: bool = False


@dataclass(frozen=True)
class ResolutionResult:
    port: Optional[PortRecord]
    match_method: str  # unlocode | alias | name_prefix | fuzzy | for_orders | unmatched
    confidence: float


def normalize_destination(raw: Optional[str]) -> str:
    """Normalize raw AIS destination string for deterministic matching."""
    if not raw:
        return ""
    s = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    s = s.upper().strip()
    s = re.sub(r"[^A-Z0-9\s\-/>._]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class DestinationResolver:
    """In-memory multi-stage AIS destination resolver."""

    def __init__(self, ports: Optional[list[PortRecord]] = None):
        self._by_locode: dict[str, PortRecord] = {}
        self._by_norm_name: dict[str, list[PortRecord]] = {}
        self._first_word_index: dict[str, list[PortRecord]] = {}
        self._fuzzy_names: list[str] = []
        self._countries: set[str] = set()

        if ports is None:
            ports = load_ports_from_file()
        self._build_index(ports)

    def _index_name(self, key: str, port: PortRecord) -> None:
        if not key:
            return
        bucket = self._by_norm_name.setdefault(key, [])
        if port not in bucket:
            bucket.append(port)

    def _build_index(self, ports: list[PortRecord]) -> None:
        for p in ports:
            self._by_locode[p.locode] = p
            self._countries.add(p.country_code)
            if p.normalized_name:
                self._index_name(p.normalized_name, p)
                first_word = p.normalized_name.split(" ", 1)[0]
                if len(first_word) >= 3:
                    self._first_word_index.setdefault(first_word, []).append(p)

            # Index parenthetical alternate spellings, e.g. "Gent (Ghent)" -> "GENT" & "GHENT"
            if p.name and "(" in p.name and ")" in p.name:
                outer = normalize_destination(re.sub(r"\([^)]*\)", " ", p.name))
                if outer and len(outer) >= 3:
                    self._index_name(outer, p)
                for inner_raw in re.findall(r"\(([^)]+)\)", p.name):
                    inner = normalize_destination(inner_raw)
                    if inner and len(inner) >= 3:
                        self._index_name(inner, p)

        # Allow common spelling "FRANKFORT" (used on European AIS feeds for Frankfurt/Main)
        # to consider DEFRA alongside USFNF so vessel coordinates disambiguate cleanly.
        if "DEFRA" in self._by_locode:
            self._index_name("FRANKFORT", self._by_locode["DEFRA"])

        # Keep fuzzy corpus focused on multi-character port names for fast matching
        self._fuzzy_names = [n for n in self._by_norm_name.keys() if len(n) >= 5]

    @property
    def port_count(self) -> int:
        return len(self._by_locode)

    def get_by_locode(self, locode: str) -> Optional[PortRecord]:
        return self._by_locode.get(locode)

    def _pick_best_candidate(
        self,
        candidates: list[PortRecord],
        *,
        country_hint: Optional[str] = None,
        vessel_lat: Optional[float] = None,
        vessel_lon: Optional[float] = None,
    ) -> PortRecord:
        if len(candidates) == 1:
            return candidates[0]
        if country_hint:
            cc_matches = [c for c in candidates if c.country_code == country_hint]
            if len(cc_matches) == 1:
                return cc_matches[0]
            if cc_matches:
                candidates = cc_matches
        if vessel_lat is not None and vessel_lon is not None and not country_hint:
            dists = [
                (haversine_km(vessel_lat, vessel_lon, c.latitude, c.longitude), c)
                for c in candidates
            ]
            min_dist = min(d for d, _ in dists)
            max_dist = max(d for d, _ in dists)
            if min_dist < 1500.0 and max_dist > 3500.0:
                nearby = [c for d, c in dists if d <= 2000.0]
                if len(nearby) == 1:
                    return nearby[0]
                if nearby:
                    candidates = nearby
        major = [c for c in candidates if c.locode in MAJOR_OIL_LOCODES]
        if len(major) == 1:
            return major[0]
        if major:
            candidates = major
        if vessel_lat is not None and vessel_lon is not None:
            return min(
                candidates,
                key=lambda c: haversine_km(vessel_lat, vessel_lon, c.latitude, c.longitude),
            )
        return candidates[0]

    def resolve(
        self,
        raw_destination: Optional[str],
        *,
        vessel_lat: Optional[float] = None,
        vessel_lon: Optional[float] = None,
    ) -> ResolutionResult:
        """Resolve an AIS destination string to a global maritime port.

        If the raw string is unmatched, retry once after stripping trailing noise
        tokens such as ``OPL``, ``ANCH`` or ``UAE``.
        """
        result = self._resolve_last_stop(raw_destination, vessel_lat=vessel_lat, vessel_lon=vessel_lon)
        if result is not None:
            return result
        result = self._resolve_cleaned(raw_destination, vessel_lat=vessel_lat, vessel_lon=vessel_lon)
        if result.port is not None or result.match_method == "for_orders":
            return result
        cleaned = normalize_destination(raw_destination)
        stripped = cleaned
        for _ in range(2):
            stripped = DESTINATION_NOISE_RE.sub("", stripped).strip()
        if stripped and stripped != cleaned:
            retry = self._resolve_cleaned(stripped, vessel_lat=vessel_lat, vessel_lon=vessel_lon)
            if retry.port is not None:
                return ResolutionResult(retry.port, retry.match_method, min(retry.confidence, 0.85))
        return result

    def _resolve_last_stop(
        self, raw_destination: Optional[str], *, vessel_lat: Optional[float], vessel_lon: Optional[float]
    ) -> Optional[ResolutionResult]:
        """The end of a route such as "NLRTM>NGESC", when it looks like a port code. None: not such a route.

        A code that we do not know is an unknown destination, and never the port that the ship came from.
        """
        stops = normalize_destination(raw_destination).split(">")
        last_stop = stops[-1].strip()
        code = PORT_CODE_START_RE.match(last_stop)
        if len(stops) < 2 or code is None or code.group(1) not in self._countries:
            return None
        return self._resolve_cleaned(last_stop, vessel_lat=vessel_lat, vessel_lon=vessel_lon)

    def _resolve_cleaned(
        self,
        raw_destination: Optional[str],
        *,
        vessel_lat: Optional[float] = None,
        vessel_lon: Optional[float] = None,
    ) -> ResolutionResult:
        cleaned = normalize_destination(raw_destination)
        if not cleaned or len(cleaned) < 2:
            return ResolutionResult(None, "unmatched", 0.0)

        # Stage 1: Explicit non-port / awaiting-orders filter
        if NON_PORT_RE.search(cleaned):
            return ResolutionResult(None, "for_orders", 1.0)

        # Stage 2: Curated exact alias lookup (anchorage codes & frequent variants)
        alias_key = re.sub(r"[\-_.]", " ", cleaned)
        alias_key = re.sub(r"\s+", " ", alias_key).strip()
        if cleaned in EXACT_ALIASES and EXACT_ALIASES[cleaned] in self._by_locode:
            return ResolutionResult(self._by_locode[EXACT_ALIASES[cleaned]], "alias", 1.0)
        if alias_key in EXACT_ALIASES and EXACT_ALIASES[alias_key] in self._by_locode:
            return ResolutionResult(self._by_locode[EXACT_ALIASES[alias_key]], "alias", 1.0)

        # Handle multi-leg / arrow formats (e.g. "CN NGB>SG SIN", "NL RTM -> BE ANR"):
        # evaluate the trailing (final destination) segment first.
        segments = [seg.strip() for seg in ROUTE_SPLIT_RE.split(cleaned) if seg.strip()]
        ordered_segments = list(reversed(segments)) if len(segments) > 1 else [cleaned]

        # Stage 3: UN/LOCODE extraction (handles "NLRTM", "NL RTM", "US-HOU", "BE ANR", etc.)
        for seg in ordered_segments:
            if seg in EXACT_ALIASES and EXACT_ALIASES[seg] in self._by_locode:
                return ResolutionResult(self._by_locode[EXACT_ALIASES[seg]], "alias", 0.98)

            # Check compact alphanumeric form first (e.g. "SG-PEBGC" or "NL RTM")
            compact = re.sub(r"[\s\-_.]", "", seg)
            if len(compact) == 5 and compact in self._by_locode:
                return ResolutionResult(self._by_locode[compact], "unlocode", 0.98)

            # Scan for embedded UN/LOCODE tokens (take the last valid UN/LOCODE in the segment)
            matches = list(UNLOCODE_COMPACT_RE.finditer(seg))
            for m in reversed(matches):
                code = m.group(1) + m.group(2)
                if code in self._by_locode:
                    # Avoid false positives on plain 5-letter English words that aren't major ports
                    # unless the segment is purely the code or has a separator/country prefix
                    is_separated = len(m.group(0)) == 6 or len(seg) <= 8
                    if is_separated or code in MAJOR_OIL_LOCODES or any(ch.isdigit() for ch in code):
                        return ResolutionResult(self._by_locode[code], "unlocode", 0.96)

        # Stage 4: Normalized Port Name & Berth/Terminal Prefix Matching
        # Handles "ROTTERDAM 3E PETROHA", "ANTWERPEN 6E HAVENDO", "SHINAS OMAN", etc.
        for seg in ordered_segments:
            alpha_seg = re.sub(r"[^A-Z0-9\s]", " ", seg)
            alpha_seg = re.sub(r"\s+", " ", alpha_seg).strip()
            if not alpha_seg:
                continue

            # Exact normalized name or synonym
            lookup_name = NAME_SYNONYMS.get(alpha_seg, alpha_seg)
            if lookup_name in self._by_norm_name:
                port = self._pick_best_candidate(
                    self._by_norm_name[lookup_name],
                    vessel_lat=vessel_lat,
                    vessel_lon=vessel_lon,
                )
                return ResolutionResult(port, "name_prefix", 0.92)

            # Progressive prefix tokens (longest 3-word, 2-word, 1-word prefix)
            words = alpha_seg.split(" ")
            for n_words in (3, 2, 1):
                if len(words) < n_words:
                    continue
                prefix = " ".join(words[:n_words])
                if prefix in EXACT_ALIASES and EXACT_ALIASES[prefix] in self._by_locode:
                    return ResolutionResult(self._by_locode[EXACT_ALIASES[prefix]], "alias", 0.90)
                mapped_prefix = NAME_SYNONYMS.get(prefix, prefix)
                if len(mapped_prefix) >= 4 and mapped_prefix in self._by_norm_name:
                    port = self._pick_best_candidate(
                        self._by_norm_name[mapped_prefix],
                        vessel_lat=vessel_lat,
                        vessel_lon=vessel_lon,
                    )
                    return ResolutionResult(port, "name_prefix", 0.88)

            # Check if any known alias appears as a standalone word inside a berth string
            # e.g., "VOPAK CHEMIEHAVEN R" or "PORT OF ROTTERDAM"
            for w in words:
                if len(w) >= 5 and w in EXACT_ALIASES and EXACT_ALIASES[w] in self._by_locode:
                    return ResolutionResult(self._by_locode[EXACT_ALIASES[w]], "alias", 0.85)

        # Stage 5: Fuzzy fallback for minor typos (e.g. "FUJARAH", "ROTTERDM", "SINGAPOR")
        target = re.sub(r"[^A-Z\s]", " ", ordered_segments[0])
        target = re.sub(r"\s+", " ", target).strip()
        first_token = target.split(" ")[0] if target else ""
        if len(first_token) >= 5:
            # Restrict fuzzy search to names starting with the same letter for speed
            same_letter = [n for n in self._fuzzy_names if n.startswith(first_token[0])]
            close = difflib.get_close_matches(first_token, same_letter, n=1, cutoff=0.86)
            if close:
                port = self._pick_best_candidate(
                    self._by_norm_name[close[0]],
                    vessel_lat=vessel_lat,
                    vessel_lon=vessel_lon,
                )
                return ResolutionResult(port, "fuzzy", 0.78)

        return ResolutionResult(None, "unmatched", 0.0)


def load_ports_from_file(path: Path = DATA_FILE) -> list[PortRecord]:
    """Load global UN/LOCODE maritime ports from the bundled gzipped JSON dataset."""
    if not path.exists():
        logger.warning("UN/LOCODE dataset not found at %s", path)
        return []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rows = json.load(f)
    rows += json.loads(ADDITIONS_FILE.read_text(encoding="utf-8"))
    return [
        PortRecord(
            locode=r["locode"],
            name=r["name"],
            normalized_name=r["normalized_name"],
            country_code=r["country_code"],
            region=normalize_region(r.get("region")),
            latitude=float(r["latitude"]),
            longitude=float(r["longitude"]),
            is_anchorage=bool(r.get("is_anchorage", False)),
        )
        for r in rows
    ]


_singleton_resolver: Optional[DestinationResolver] = None


def get_destination_resolver() -> DestinationResolver:
    """Return a cached process-wide DestinationResolver instance."""
    global _singleton_resolver
    if _singleton_resolver is None:
        _singleton_resolver = DestinationResolver()
        logger.info("Loaded DestinationResolver with %d maritime ports", _singleton_resolver.port_count)
    return _singleton_resolver


async def ensure_unlocode_ports_seeded(session: AsyncSession) -> int:
    """Idempotently fill ``unlocode_ports`` from the bundled dataset, and link its codes to our own ports."""
    ports = load_ports_from_file()
    total = (await session.execute(select(func.count()).select_from(UnlocodePort))).scalar() or 0
    if total < len(ports):
        for i in range(0, len(ports), _SEED_BATCH):
            values = [asdict(port) for port in ports[i : i + _SEED_BATCH]]
            stmt = pg_insert(UnlocodePort).values(values).on_conflict_do_nothing(index_elements=["locode"])
            await session.execute(stmt)
        await session.commit()
        total = (await session.execute(select(func.count()).select_from(UnlocodePort))).scalar() or 0
        logger.info("Seeded unlocode_ports table (%d rows)", total)
    await link_codes_to_ports(session)
    return total
