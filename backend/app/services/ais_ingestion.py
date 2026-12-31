"""AIS data ingestion service via aisstream.io and Open Waters AIS WebSockets."""

import asyncio
import json
import logging
import math
import re
from datetime import datetime, timezone
from functools import partial
from typing import Optional

import httpx
import websockets
from sqlalchemy import select

from app.config import settings
from app.database import async_session
from app.models import Vessel, VesselPosition
from app.services.identity_log import flush_identities, note_identity
from app.services.vessel_dedup_audit import (
    _fetch_hormuz_real_ais_provenance,
    cleanup_duplicate_vessels,
)
from app.services.vessel_writer import flush_vessels_and_positions, run_with_deadlock_retry
from app.utils.geo import _ensure_utc, bow_direction, haversine_km, is_plausible_move, is_valid_coordinate, known_speed
from app.utils.mmsi_mid import (
    flag_from_mmsi,
    is_mmsi_flag_compatible,
    is_plausible_tanker_aspect_ratio,
    is_valid_imo,
    normalize_flag_code,
    read_imo,
)
from app.utils.port_zones import is_small_barge_or_harbor_craft, port_zone_boxes
from app.utils.tanker_types import SOURCE_HORMUZ_NOW
from app.services import openwaters_boxes, openwaters_list
from app.services.ais_coverage import (
    AISCoverageController,
    read_host_available_mb,
    read_process_rss_mb,
)
from app.ws_manager import manager

logger = logging.getLogger(__name__)
# httpx logs every request URL; the Open Waters tanker list's carries hundreds of boxes
logging.getLogger("httpx").setLevel(logging.WARNING)


from app.types.ais import AISPositionReport, AISShipDimension, AISEta, AISShipStaticData, AISMetaData, AISMessage

# AIS tanker ship type codes
TANKER_TYPES = set(range(80, 90))

# Focused bounding boxes around the 8 key oil tanker chokepoints
# Format: (min_lat, min_lon, max_lat, max_lon)
CHOKEPOINT_BBOXES = [
    (22.0, 48.0, 30.5, 62.0),     # Strait of Hormuz + full Persian Gulf & Gulf of Oman
    (0.5, 98.0, 7.0, 105.5),      # Strait of Malacca (Singapore to Andaman Sea)
    (20.0, 31.5, 32.5, 35.5),     # Suez Canal + northern/central Red Sea
    (10.5, 38.0, 20.0, 46.5),     # Bab el-Mandeb + southern Red Sea & Gulf of Aden
    (40.0, 27.5, 42.0, 30.5),     # Turkish Straits / Bosphorus (Black Sea mouth + Marmara Sea)
    (54.0, 9.5, 57.5, 14.5),      # Danish Straits (Baltic Sea exits)
    (-37.0, 16.5, -32.0, 21.5),   # Cape of Good Hope (southern Africa rounding)
    (7.5, -80.5, 10.5, -77.5),    # Panama Canal (Pacific + Caribbean approaches)
]

# Additional coastal oil-corridor & major hub bounding boxes subscribed on
# aisstream.io (Open Waters has an area limit and gets its own boxes, see
# app/services/openwaters_boxes.py). Bridges key blind spots between chokepoints without global noise.
CORRIDOR_BBOXES = [
    (5.0, 66.0, 23.5, 82.0),      # West India & Sri Lanka (Jamnagar, Mumbai, Colombo — Hormuz <-> Malacca)
    (30.5, 22.0, 38.0, 36.5),     # Eastern Mediterranean & Aegean (Suez <-> Bosporus + Laconian Gulf STS)
    (34.5, -9.2, 38.5, 3.0),      # Strait of Gibraltar & Western Med approach (incl. Sines anchorage)
    (49.0, -5.5, 54.0, 6.5),      # English Channel & Rotterdam / ARA refining hub
    (21.0, 113.0, 33.0, 125.0),   # East / South China Sea (Zhoushan, Ningbo, Taiwan Strait)
    (25.0, -98.0, 30.5, -87.0),   # US Gulf Coast (Houston, Corpus Christi, LOOP crude exports)
]

# Tight boxes around big oil terminals outside the zones above, so their berth/anchorage
# polygons (app/utils/port_zones.py) see port calls. aisstream.io only; each box hugs one
# terminal cluster to keep non-tanker message volume low. Coverage inside a box still depends
# on aisstream's shore receivers (e.g. Ningbo, Kharg and Muscat sit inside boxes but are
# nearly silent).
TERMINAL_BBOXES = [
    (23.5, 37.6, 24.4, 38.6),       # Yanbu
    (36.9, 14.9, 37.5, 15.6),       # Augusta (Sicily)
    (36.7, 6.6, 37.2, 7.3),         # Skikda
    (45.4, 13.3, 45.9, 14.0),       # Trieste
    (53.4, 7.6, 54.1, 8.4),         # Wilhelmshaven (Jade)
    (60.6, 4.5, 61.0, 5.3),         # Mongstad
    (60.3, -1.6, 60.8, -0.9),       # Sullom Voe
    (44.4, 37.3, 44.9, 38.2),       # Novorossiysk & CPC
    (59.5, 27.8, 60.5, 29.0),       # Primorsk & Ust-Luga
    (68.8, 32.8, 69.4, 33.7),       # Murmansk
    (43.4, 50.8, 43.8, 51.4),       # Aktau
    (35.4, 119.6, 36.3, 120.7),     # Qingdao & Dongjiakou
    (38.7, 121.4, 39.2, 122.1),     # Dalian
    (35.2, 129.2, 35.7, 129.8),     # Ulsan
    (34.4, 127.4, 35.0, 128.0),     # Yeosu
    (35.2, 139.5, 35.7, 140.2),     # Tokyo Bay (Chiba, Yokohama)
    (42.5, 132.8, 42.9, 133.4),     # Kozmino
    (19.9, 86.4, 20.5, 87.1),       # Paradip
    (3.9, 6.7, 4.6, 7.4),           # Bonny
    (5.0, 4.6, 5.8, 5.6),           # Escravos & Forcados
    (-9.0, 12.9, -8.5, 13.4),       # Luanda
    (33.5, -118.4, 33.9, -117.9),   # Long Beach / Los Angeles
    (60.85, -146.9, 61.2, -146.2),  # Valdez
    (19.9, -92.4, 20.5, -91.7),     # Cayo Arcas
    (9.9, -65.2, 10.5, -64.6),      # Jose
    (10.3, -71.9, 11.3, -71.3),     # Lake Maracaibo
    (-24.0, -45.7, -22.8, -44.0),   # Angra dos Reis & São Sebastião
]

AISSTREAM_BBOXES = CHOKEPOINT_BBOXES + CORRIDOR_BBOXES + TERMINAL_BBOXES

# Display names, index-aligned with CHOKEPOINT_BBOXES / CORRIDOR_BBOXES.
CHOKEPOINT_BBOX_NAMES = [
    "Strait of Hormuz",
    "Strait of Malacca",
    "Suez Canal",
    "Bab el-Mandeb",
    "Turkish Straits (Bosporus)",
    "Danish Straits",
    "Cape of Good Hope",
    "Panama Canal",
]
CORRIDOR_BBOX_NAMES = [
    "West India & Sri Lanka",
    "Eastern Med & Aegean",
    "Strait of Gibraltar",
    "English Channel & ARA",
    "East / South China Sea",
    "US Gulf Coast",
]
TERMINAL_BBOX_NAMES = [
    "Yanbu",
    "Augusta",
    "Skikda",
    "Trieste",
    "Wilhelmshaven",
    "Mongstad",
    "Sullom Voe",
    "Novorossiysk & CPC",
    "Primorsk & Ust-Luga",
    "Murmansk",
    "Aktau",
    "Qingdao",
    "Dalian",
    "Ulsan",
    "Yeosu",
    "Tokyo Bay",
    "Kozmino",
    "Paradip",
    "Bonny",
    "Escravos & Forcados",
    "Luanda",
    "Long Beach",
    "Valdez",
    "Cayo Arcas",
    "Jose",
    "Lake Maracaibo",
    "Angra dos Reis & São Sebastião",
]
assert len(CHOKEPOINT_BBOX_NAMES) == len(CHOKEPOINT_BBOXES)
assert len(CORRIDOR_BBOX_NAMES) == len(CORRIDOR_BBOXES)
assert len(TERMINAL_BBOX_NAMES) == len(TERMINAL_BBOXES)


def get_monitored_zones() -> list[dict]:
    """Zones AIS data is fetched for, as served to the map UI (single source of truth)."""
    zones = []
    for kind, names, boxes in (
        ("primary", CHOKEPOINT_BBOX_NAMES, CHOKEPOINT_BBOXES),
        ("corridor", CORRIDOR_BBOX_NAMES, CORRIDOR_BBOXES),
        ("terminal", TERMINAL_BBOX_NAMES, TERMINAL_BBOXES),
    ):
        for name, (min_lat, min_lon, max_lat, max_lon) in zip(names, boxes):
            zones.append({
                "name": name,
                "kind": kind,
                "min_lat": min_lat, "min_lon": min_lon,
                "max_lat": max_lat, "max_lon": max_lon,
            })
    return zones

POSITION_MSG_TYPES = (
    "PositionReport",
    "StandardClassBPositionReport",
    "ExtendedClassBPositionReport",
    "LongRangeAisBroadcastMessage",
)
STATIC_MSG_TYPES = ("ShipStaticData", "StaticDataReport")

MAX_PENDING_POSITIONS = 10000
MAX_KNOWN_NON_TANKERS = 150000
SUSPECT_POSITION_QUORUM = 3

# Regex for Go time.String() format used by aisstream.io, e.g. "2026-04-23 18:42:33.749439468 +0000 UTC"
_GO_TIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(?:\.(\d+))?\s*([+-]\d{2}:?\d{2})?(?:\s+UTC)?$"
)

from app.utils.dimensions import DimensionGuard, dwt_fit, would_correct
from app.utils.cargo import (
    DWT_SOURCE_HORMUZ_NOW,
    contradicts_hull,
    estimate_dwt_from_dimensions,
    is_another_ships_dwt,
    is_draft_physically_valid,
    own_dwt,
)


def sanitize_ais_draft(raw_draft: object, length_m: Optional[float] = None) -> Optional[float]:
    """Validate and normalize AIS MaximumStaticDraught into meters.

    AISstream.io and Open Waters deliver MaximumStaticDraught already in meters
    (e.g. 14.5). Raw NMEA / legacy feeds encode 1/10-meter integers (e.g. 145
    for 14.5 m). Rejects the 25.5 m ITU-R M.1371 sentinel and any draft outside
    physical hull-length bounds (e.g., 10x-divided 1.91 m / 2.05 m VLCC glitches).
    """
    if raw_draft is None or isinstance(raw_draft, bool):
        return None
    try:
        val = float(raw_draft)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    if val > 25.5:
        if val <= 255.0:
            val = val / 10.0
        else:
            return None
    if not is_draft_physically_valid(val, length_m=length_m):
        return None
    return round(val, 2)

from app.services.hormuz_now_ingestion import (
    SYNTHETIC_MMSI_BASE,
    are_lengths_compatible,
    are_likely_same_vessel,
    is_synthetic_mmsi,
    normalize_vessel_name,
    poll_hormuz_now_forever,
    synthetic_mmsi_for_hormuz_id,
)
from app.services.digitraffic_ingestion import poll_digitraffic_forever
from app.services.barentswatch_ingestion import BarentsWatchAuthError, poll_barentswatch_forever

# In-memory caches to avoid excessive DB writes and UI updates
_last_saved_positions = {}
_last_trusted_positions = {}  # MMSI -> {"lat", "lon", "time", "source"} of latest accepted position
_last_real_ais_positions: dict[int, dict] = {}  # MMSI -> latest non-hormuz_now position
_suspect_positions = {}       # MMSI -> list[{"lat", "lon", "time"}] awaiting quorum
_last_vessel_db_updates = {}
_last_ui_updates = {}
_last_seen_timestamps = {}
_known_drafts = {}
_known_dwts: dict[int, float] = {}     # MMSI -> positive DWT for small-craft guard
_sourced_dwts: set[int] = set()        # MMSIs whose DWT is not our guess from length x beam
_known_lengths: dict[int, float] = {}  # MMSI -> positive hull length (m)
_known_beams: dict[int, float] = {}    # MMSI -> positive hull beam (m)
_dimension_guard = DimensionGuard()    # stops feeds from flip-flopping a vessel's size
_known_flags: dict[int, str] = {}      # MMSI -> canonical ISO2 flag code
_known_tankers = set()         # MMSIs confirmed to be commercial tankers
_known_non_tankers = set()     # MMSIs confirmed to be non-tankers
_known_short_vessels = set()   # MMSIs confirmed to be <MIN_TANKER_LENGTH_M harbor/barge craft
_pending_positions = {}        # MMSI -> (msg, pos_key) buffered while awaiting static data
_vessel_name_to_mmsi: dict[str, set[int]] = {}     # Canonical vessel name -> set of real ITU MMSIs
_synthetic_name_to_mmsi: dict[str, set[int]] = {}  # Canonical vessel name -> set of synthetic 990M+ MMSIs
_real_mmsi_names: dict[int, str] = {}              # Real ITU MMSI -> latest clean vessel name
_imo_to_active_mmsi: dict[int, int] = {}           # Valid 7-digit IMO -> canonical active real MMSI


_IMO_COLLISION_LOG_COOLDOWN_S = 6 * 3600.0
_imo_collision_last_logged: dict[tuple[int, int], float] = {}


def _should_log_imo_collision(imo: int, mmsi: int, now_ts: float) -> bool:
    """Rate-limit repeated unpositioned IMO-collision log lines to once per pair per cooldown."""
    key = (int(imo), int(mmsi))
    last = _imo_collision_last_logged.get(key)
    if last is not None and now_ts - last < _IMO_COLLISION_LOG_COOLDOWN_S:
        return False
    if len(_imo_collision_last_logged) > 5000:
        cutoff = now_ts - _IMO_COLLISION_LOG_COOLDOWN_S
        for k in [k for k, v in _imo_collision_last_logged.items() if v < cutoff]:
            _imo_collision_last_logged.pop(k, None)
    _imo_collision_last_logged[key] = now_ts
    return True


# A second MMSI broadcasting the same name from the same spot as an IMO-registered ship is an echo
# (a misconfigured second transponder or a relay that rewrites the MMSI), not a second hull. The
# 30-minute dedup audit retires it, but every new message put it straight back on the map.
TWIN_ECHO_MAX_KM = 1.0
TWIN_ECHO_MAX_AGE_S = 1800.0
TWIN_SAME_HULL_MAX_LENGTH_DIFF = 0.25  # same as the audit's SAME_HULL_MAX_LENGTH_DIFF
_suppressed_twin_positions: dict[int, int] = {}  # echo MMSI -> positions dropped
_imo_mmsi_cache: tuple[float, set[int]] = (0.0, set())


def _mmsis_with_active_imo(now_ts: float) -> set[int]:
    """MMSIs that own a valid IMO in this process, refreshed at most once a minute."""
    global _imo_mmsi_cache
    built_at, mmsis = _imo_mmsi_cache
    if now_ts - built_at > 60.0:
        mmsis = set(_imo_to_active_mmsi.values())
        _imo_mmsi_cache = (now_ts, mmsis)
    return mmsis


def _twin_echo_of(mmsi: int, name: Optional[str], lat: float, lon: float, timestamp: datetime) -> Optional[int]:
    """The IMO-registered MMSI this position echoes, or None.

    Echo: same name, this MMSI has no IMO, the other has one, it was heard within
    TWIN_ECHO_MAX_KM and TWIN_ECHO_MAX_AGE_S of this fix, and the hull lengths don't differ by
    more than the audit's same-hull limit.
    """
    if is_synthetic_mmsi(mmsi):
        return None
    norm = normalize_vessel_name(name or _real_mmsi_names.get(mmsi))
    group = _vessel_name_to_mmsi.get(norm) if norm else None
    if not group or isinstance(group, int) or len(group) < 2:
        return None
    with_imo = _mmsis_with_active_imo(timestamp.timestamp())
    if mmsi in with_imo:
        return None
    for other in group:
        if other == mmsi or other not in with_imo:
            continue
        tp = _last_trusted_positions.get(other)
        if not tp or tp.get("time") is None:
            continue
        if abs((timestamp - _ensure_utc(tp["time"])).total_seconds()) > TWIN_ECHO_MAX_AGE_S:
            continue
        if haversine_km(tp["lat"], tp["lon"], lat, lon) > TWIN_ECHO_MAX_KM:
            continue
        len_a, len_b = _known_lengths.get(mmsi), _known_lengths.get(other)
        if len_a and len_b and abs(len_a - len_b) > TWIN_SAME_HULL_MAX_LENGTH_DIFF * max(len_a, len_b):
            continue
        return other
    return None


def _register_real_vessel_name(name: Optional[str], mmsi: int) -> None:
    """Index a real (non-synthetic) MMSI by canonical vessel name."""
    if is_synthetic_mmsi(mmsi) or not name:
        return
    clean_name = name.strip()
    if clean_name:
        _real_mmsi_names[mmsi] = clean_name
    norm = normalize_vessel_name(clean_name)
    if not norm:
        return
    existing = _vessel_name_to_mmsi.get(norm)
    if isinstance(existing, int):
        _vessel_name_to_mmsi[norm] = {existing, mmsi}
    elif existing is None:
        _vessel_name_to_mmsi[norm] = {mmsi}
    else:
        existing.add(mmsi)


def _register_synthetic_vessel_name(name: Optional[str], mmsi: int) -> None:
    """Index a synthetic 990M+ MMSI by canonical vessel name."""
    if not is_synthetic_mmsi(mmsi) or not name:
        return
    norm = normalize_vessel_name(name)
    if not norm:
        return
    existing = _synthetic_name_to_mmsi.get(norm)
    if isinstance(existing, int):
        _synthetic_name_to_mmsi[norm] = {existing, mmsi}
    elif existing is None:
        _synthetic_name_to_mmsi[norm] = {mmsi}
    else:
        existing.add(mmsi)


def _unregister_mmsi_from_caches(mmsi: int) -> None:
    """Remove a superseded/retired MMSI from active routing and position caches."""
    _last_trusted_positions.pop(mmsi, None)
    _last_real_ais_positions.pop(mmsi, None)
    _last_saved_positions.pop(mmsi, None)
    _last_seen_timestamps.pop(mmsi, None)
    _last_vessel_db_updates.pop(mmsi, None)
    _last_ui_updates.pop(mmsi, None)
    _suspect_positions.pop(mmsi, None)
    _real_mmsi_names.pop(mmsi, None)
    for index in (_vessel_name_to_mmsi, _synthetic_name_to_mmsi):
        empty_keys: list[str] = []
        for norm, members in index.items():
            if isinstance(members, set):
                members.discard(mmsi)
                if not members:
                    empty_keys.append(norm)
            elif members == mmsi:
                empty_keys.append(norm)
        for key in empty_keys:
            index.pop(key, None)
    stale_imos = [imo for imo, active_mmsi in _imo_to_active_mmsi.items() if active_mmsi == mmsi]
    for imo in stale_imos:
        _imo_to_active_mmsi.pop(imo, None)


def _extract_dimensions(dimension: Optional[dict]) -> tuple[Optional[float], Optional[float]]:
    """Extract (length_m, beam_m) from an AIS Dimension dict ({A, B, C, D})."""
    if not isinstance(dimension, dict) or not dimension:
        return None, None
    try:
        a = float(dimension.get("A") or 0)
        b = float(dimension.get("B") or 0)
        c = float(dimension.get("C") or 0)
        d = float(dimension.get("D") or 0)
    except (TypeError, ValueError):
        return None, None
    length = (a + b) if (a + b) > 0 else None
    beam = (c + d) if (c + d) > 0 else None
    return length, beam

# In-memory batch accumulators
_vessel_batch = {}
_position_batch = []
_short_vessel_dim_updates: dict[int, dict] = {}
_retire_vessel_mmsis: set[int] = set()
_clear_imo_vessel_mmsis: set[int] = set()
_batch_lock = asyncio.Lock()

# One-time structure logging
_logged_structures = set()

# Per-source ingestion telemetry
_source_stats = {
    "aisstream": {"messages_received": 0, "tanker_positions": 0, "dropped_glitches": 0, "last_message_at": None},
    "openwaters": {"messages_received": 0, "tanker_positions": 0, "dropped_glitches": 0, "last_message_at": None, "sub_sources": {}},
    "hormuz_now": {"messages_received": 0, "tanker_positions": 0, "dropped_glitches": 0, "last_message_at": None},
    "digitraffic": {"messages_received": 0, "tanker_positions": 0, "dropped_glitches": 0, "last_message_at": None},
    "barentswatch": {"messages_received": 0, "tanker_positions": 0, "dropped_glitches": 0, "last_message_at": None},
}

# Worldwide-vs-zones switch for aisstream.io and the live socket it may need to close.
_coverage = AISCoverageController.from_settings()
_aisstream_ws = None
COVERAGE_SAMPLE_SECONDS = 10.0


def _parse_ais_timestamp(timestamp_str: Optional[str], fallback: datetime) -> datetime:
    """Parse AIS timestamp strings from both ISO 8601 (Open Waters) and Go time.String() (aisstream.io)."""
    if not timestamp_str or not isinstance(timestamp_str, str):
        return fallback
    raw = timestamp_str.strip()
    if not raw:
        return fallback
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        pass

    m = _GO_TIME_RE.match(raw)
    if m:
        base, frac, tz_part = m.groups()
        iso = base.replace(" ", "T")
        if frac:
            iso += "." + frac[:6].ljust(6, "0")
        if tz_part:
            if ":" not in tz_part and len(tz_part) == 5:
                tz_part = f"{tz_part[:3]}:{tz_part[3:]}"
            iso += tz_part
        else:
            iso += "+00:00"
        try:
            dt = datetime.fromisoformat(iso)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            pass
    return fallback


def get_ingestion_stats() -> dict:
    """Return a snapshot of per-source AIS ingestion statistics."""
    aisstream = (
        {"aisstream": dict(_source_stats["aisstream"]), **_coverage.stats()} if settings.AISSTREAM_ENABLED else {}
    )
    return {
        **aisstream,
        "openwaters": {
            **_source_stats["openwaters"],
            "sub_sources": dict(_source_stats["openwaters"]["sub_sources"]),
        },
        "hormuz_now": dict(_source_stats["hormuz_now"]),
        "digitraffic": dict(_source_stats["digitraffic"]),
        "barentswatch": dict(_source_stats["barentswatch"]),
        "known_tankers": len(_known_tankers),
        "known_short_vessels": len(_known_short_vessels),
        "pending_positions": len(_pending_positions),
        "known_non_tankers": len(_known_non_tankers),
        "suppressed_twin_mmsis": len(_suppressed_twin_positions),
        "suppressed_twin_positions": sum(_suppressed_twin_positions.values()),
    }


async def start_ais_ingestion():
    """Main AIS ingestion loop — connects to configured AIS streams and processes messages."""

    try:
        async def _startup_dedup():
            async with async_session() as cleanup_session:
                return await cleanup_duplicate_vessels(cleanup_session, dry_run=False)

        dedup_summary = await run_with_deadlock_retry(
            _startup_dedup,
            label="startup_cleanup_duplicate_vessels",
        )
        logger.info(
            "Startup duplicate/hijack cleanup resolved %d items",
            dedup_summary.get("total_resolved", 0),
        )
    except Exception as e:
        logger.warning(f"Startup duplicate/hijack cleanup skipped: {e}")

    # ── Seed Whitelist & Last Trusted Positions ──
    logger.info("Seeding known tankers whitelist from database...")
    try:
        async with async_session() as session:
            result = await session.execute(
                select(
                    Vessel.mmsi,
                    Vessel.imo,
                    Vessel.flag,
                    Vessel.draft,
                    Vessel.length,
                    Vessel.beam,
                    Vessel.dwt,
                    Vessel.dwt_source,
                    Vessel.name,
                    Vessel.last_lat,
                    Vessel.last_lon,
                    Vessel.last_seen,
                    Vessel.last_source,
                ).where(Vessel.ship_type.in_(TANKER_TYPES))
            )
            seeded_positions = 0
            excluded_short = 0
            imo_best_rank: dict[int, tuple[int, float, int]] = {}
            hormuz_mid_mismatch_mmsis: list[int] = []
            for row in result.all():
                if row.dwt is not None and row.dwt > 0 and not is_another_ships_dwt(
                    row.dwt, row.dwt_source, row.length, row.beam
                ):
                    _known_dwts[row.mmsi] = row.dwt
                    if own_dwt(row.dwt, row.dwt_source):
                        _sourced_dwts.add(row.mmsi)
                if row.length is not None and row.length > 0:
                    _known_lengths[row.mmsi] = row.length
                if row.beam is not None and row.beam > 0:
                    _known_beams[row.mmsi] = row.beam
                if is_small_barge_or_harbor_craft(row.length, row.dwt, row.beam):
                    if len(_known_short_vessels) < MAX_KNOWN_NON_TANKERS:
                        _known_short_vessels.add(row.mmsi)
                    excluded_short += 1
                    continue
                _known_tankers.add(row.mmsi)
                if is_draft_physically_valid(row.draft, length_m=row.length):
                    _known_drafts[row.mmsi] = row.draft

                raw_flag = getattr(row, "flag", None)
                row_flag = (
                    (None if is_synthetic_mmsi(row.mmsi) else flag_from_mmsi(row.mmsi))
                    or normalize_flag_code(raw_flag)
                )
                if row_flag:
                    _known_flags[row.mmsi] = row_flag

                _register_real_vessel_name(row.name, row.mmsi)
                if is_synthetic_mmsi(row.mmsi) and is_valid_coordinate(row.last_lat, row.last_lon):
                    _register_synthetic_vessel_name(row.name, row.mmsi)

                row_imo = getattr(row, "imo", None)
                if (
                    is_valid_imo(row_imo)
                    and not is_synthetic_mmsi(row.mmsi)
                    and is_valid_coordinate(row.last_lat, row.last_lon)
                ):
                    seen_score = (
                        _ensure_utc(row.last_seen).timestamp()
                        if isinstance(row.last_seen, datetime)
                        else 0.0
                    )
                    norm_raw_flag = normalize_flag_code(raw_flag)
                    mid_flag_score = (
                        1
                        if (norm_raw_flag is not None and is_mmsi_flag_compatible(row.mmsi, norm_raw_flag))
                        else 0
                    )
                    imo_rank = (mid_flag_score, seen_score, row.mmsi)
                    if row_imo not in imo_best_rank or imo_rank >= imo_best_rank[row_imo]:
                        imo_best_rank[row_imo] = imo_rank
                        _imo_to_active_mmsi[row_imo] = row.mmsi

                if row.last_seen is not None and is_valid_coordinate(row.last_lat, row.last_lon):
                    ts = row.last_seen
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    row_source = getattr(row, "last_source", None)
                    _last_trusted_positions[row.mmsi] = {
                        "lat": row.last_lat,
                        "lon": row.last_lon,
                        "time": ts,
                        "source": row_source,
                    }
                    if (
                        not is_synthetic_mmsi(row.mmsi)
                        and row_source is not None
                        and row_source != "hormuz_now"
                    ):
                        _last_real_ais_positions[row.mmsi] = {
                            "lat": row.last_lat,
                            "lon": row.last_lon,
                            "time": ts,
                            "source": row_source,
                        }
                    elif (
                        not is_synthetic_mmsi(row.mmsi)
                        and row_source == "hormuz_now"
                        and not is_mmsi_flag_compatible(row.mmsi, raw_flag)
                    ):
                        hormuz_mid_mismatch_mmsis.append(row.mmsi)
                    seeded_positions += 1

            if hormuz_mid_mismatch_mmsis:
                provenance = await _fetch_hormuz_real_ais_provenance(session, hormuz_mid_mismatch_mmsis)
                for mmsi, prov in provenance.items():
                    latest = prov.get("latest_real_pos")
                    if prov.get("has_real_in_hormuz") and latest is not None:
                        latest_ts = getattr(latest, "time", None)
                        _last_real_ais_positions[mmsi] = {
                            "lat": latest.latitude,
                            "lon": latest.longitude,
                            "time": _ensure_utc(latest_ts) if isinstance(latest_ts, datetime) else datetime.now(timezone.utc),
                            "source": getattr(latest, "source", None) or "ais",
                        }
        logger.info(
            f"Loaded {len(_known_tankers)} known tankers into whitelist "
            f"({seeded_positions} with trusted last positions, "
            f"{len(_vessel_name_to_mmsi)} indexed by name, "
            f"{excluded_short} short craft excluded)."
        )
    except Exception as e:
        logger.error(f"Failed to seed whitelist: {e}")

    tasks = []
    if not settings.AISSTREAM_ENABLED:
        logger.info("aisstream.io is switched off (AISSTREAM_ENABLED).")
    elif settings.AIS_API_KEY and settings.AIS_API_KEY != "your_aisstream_api_key_here":
        tasks.append(_run_stream_loop("aisstream.io", _connect_and_consume_aisstream))
        tasks.append(_coverage_monitor_loop())
    else:
        logger.warning("AIS_API_KEY is not configured; skipping aisstream.io connection.")

    if settings.OPENWATERS_ENABLED:
        for side in ("west", "east"):
            tasks.append(
                _run_stream_loop(f"openwaters.io {side}", partial(_connect_and_consume_openwaters, side == "east"))
            )
        if settings.OPENWATERS_API_KEY:  # without a token the list takes only 100 sq°
            tasks.append(_run_stream_loop("openwaters.io tanker list", _poll_openwaters_tanker_list))

    if settings.HORMUZ_NOW_ENABLED:
        tasks.append(_run_stream_loop("hormuz.now", _poll_and_consume_hormuz_now))

    if settings.DIGITRAFFIC_ENABLED:
        tasks.append(_run_stream_loop("digitraffic", _poll_and_consume_digitraffic))

    if settings.BARENTSWATCH_CLIENT_ID and settings.BARENTSWATCH_CLIENT_SECRET:
        tasks.append(_run_stream_loop("barentswatch", _poll_and_consume_barentswatch))
    else:
        logger.info("BARENTSWATCH_CLIENT_ID/SECRET not set; skipping the Norwegian open AIS feed.")

    if not tasks:
        logger.error("No AIS stream sources enabled or configured!")
        return

    await asyncio.gather(*tasks)


async def _coverage_monitor_loop():
    """Sample ingest load every few seconds; drop worldwide coverage back to zones when told to."""
    loop = asyncio.get_event_loop()
    while True:
        try:
            await _coverage_monitor_tick(loop)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never let telemetry take the AIS feeds down
            logger.error(f"AIS coverage monitor error: {e}")


async def _coverage_monitor_tick(loop) -> None:
    started = loop.time()
    await asyncio.sleep(COVERAGE_SAMPLE_SECONDS)
    lag_ms = max(0.0, (loop.time() - started - COVERAGE_SAMPLE_SECONDS) * 1000.0)
    stats = _source_stats["aisstream"]
    reason = _coverage.sample(
        loop.time(),
        stats["messages_received"],
        stats["tanker_positions"],
        read_process_rss_mb(),
        read_host_available_mb(),
        lag_ms,
    )
    if reason:
        logger.warning(
            f"AIS worldwide coverage switched back to zones ({reason}); load while global: {_coverage.stats()}"
        )
        ws = _aisstream_ws
        if ws is not None:
            try:
                await ws.close()  # the stream loop reconnects with the zone boxes
            except Exception as e:
                logger.warning(f"Closing aisstream socket after coverage revert failed: {e}")


AIS_STREAM_STABLE_SECONDS = 60.0
# A stream normally brings dozens of messages a second, so this long without any means that it is dead
AIS_STREAM_SILENCE_SECONDS = 180.0


async def _run_stream_loop(
    source_name: str,
    connect_fn,
    stable_seconds: float = AIS_STREAM_STABLE_SECONDS,
    initial_backoff: float = 5.0,
):
    """Reconnect loop with exponential backoff for a single AIS stream source."""
    backoff = initial_backoff
    consecutive_drops = 0
    while True:
        loop_start = asyncio.get_event_loop().time()
        try:
            await connect_fn()
            backoff = initial_backoff
            consecutive_drops = 0
        except asyncio.CancelledError:
            logger.info(f"AIS ingestion ({source_name}) cancelled")
            break
        except websockets.ConnectionClosed as e:
            if asyncio.get_event_loop().time() - loop_start >= stable_seconds:
                consecutive_drops = 0
                backoff = initial_backoff
            consecutive_drops += 1
            log_fn = logger.info if consecutive_drops < 3 else logger.warning
            log_fn(
                f"AIS ({source_name}) connection closed ({e.__class__.__name__}: {e}). "
                f"Reconnecting in {backoff}s..."
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, 60)
        except (TimeoutError, ConnectionRefusedError):
            if asyncio.get_event_loop().time() - loop_start >= stable_seconds:
                consecutive_drops = 0
                backoff = initial_backoff
            consecutive_drops += 1
            logger.warning(f"AIS ({source_name}) connection timeout/refused. Reconnecting in {backoff}s...")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, 60)
        except Exception as e:
            if asyncio.get_event_loop().time() - loop_start >= stable_seconds:
                consecutive_drops = 0
                backoff = initial_backoff
            err_msg = str(e).lower()
            if "invalid token" in err_msg or "policy violation" in err_msg or "1008" in err_msg:
                logger.warning(
                    f"AIS ({source_name}) rejected credentials ({e.__class__.__name__}: {e}). "
                    "Stopping retries until configuration is updated."
                )
                break
            logger.error(f"AIS ({source_name}) disrupted ({e.__class__.__name__}: {e}). Reconnecting in {backoff}s...")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, 60)


async def _messages(ws, source_name: str):
    """The messages of a stream. Raises TimeoutError when it stays open but sends nothing, so that we reconnect."""
    while True:
        try:
            raw_msg = await asyncio.wait_for(ws.recv(), timeout=AIS_STREAM_SILENCE_SECONDS)
        except TimeoutError:
            logger.warning(f"AIS ({source_name}) is connected but sent nothing for {AIS_STREAM_SILENCE_SECONDS:.0f}s")
            raise
        yield raw_msg


async def _connect_and_consume_aisstream():
    """Connect to aisstream.io WebSocket and consume messages."""
    # aisstream.io expects [[top-left lat, top-left lon], [bottom-right lat, bottom-right lon]]
    subscribe_msg = {
        "APIKey": settings.AIS_API_KEY,
        "BoundingBoxes": [
            [[max_lat, min_lon], [min_lat, max_lon]]
            for (min_lat, min_lon, max_lat, max_lon) in _coverage.subscription_boxes(AISSTREAM_BBOXES)
        ],
        "FilterMessageTypes": list(POSITION_MSG_TYPES + STATIC_MSG_TYPES),
    }

    logger.info(f"Connecting to aisstream.io at {settings.AIS_WS_URL}...")
    key_masked = settings.AIS_API_KEY[:4] + "***" + settings.AIS_API_KEY[-4:] if len(settings.AIS_API_KEY) > 8 else "***"
    logger.info(f"Using aisstream.io API Key: {key_masked}")

    async with websockets.connect(
        settings.AIS_WS_URL,
        open_timeout=30,
    ) as ws:
        global _aisstream_ws
        _aisstream_ws = ws
        await ws.send(json.dumps(subscribe_msg))
        if _coverage.global_active:
            logger.info(f"✅ Connected to aisstream.io — WORLDWIDE coverage (mode={_coverage.mode})")
        else:
            logger.info(
                f"✅ Connected to aisstream.io — receiving AIS data across "
                f"{len(AISSTREAM_BBOXES)} zones ({len(CHOKEPOINT_BBOXES)} chokepoints + {len(CORRIDOR_BBOXES)} oil corridors + "
                f"{len(TERMINAL_BBOXES)} oil terminals)"
            )

        async for raw_msg in _messages(ws, "aisstream"):
            try:
                msg = json.loads(raw_msg)
                _source_stats["aisstream"]["messages_received"] += 1
                _source_stats["aisstream"]["last_message_at"] = datetime.now(timezone.utc).isoformat()
                if isinstance(msg.get("MetaData"), dict):
                    msg["MetaData"]["Source"] = "aisstream"
                await _process_message(msg)
            except json.JSONDecodeError:
                logger.warning("Invalid JSON from aisstream.io")
            except Exception as e:
                logger.error(f"Error processing aisstream.io message: {e}")


OPENWATERS_PERSONAL_AREA = 400.0
# Static data last applied from the tanker list, so unchanged details are not processed again
_listed_static: dict[int, dict] = {}


async def _apply_tanker_list(features: list[dict]) -> tuple[int, int]:
    """Feed listed tankers through the stream's handlers.

    Returns how many were newer than what we had, and how many of those we did not know.
    """
    newer = unknown = 0
    for index, feature in enumerate(features):
        if index % 200 == 0:
            await asyncio.sleep(0)  # let the streams be read while working through the list
        position = openwaters_list.position_message(feature)
        mmsi = position["MetaData"]["MMSI"]
        seen = _parse_ais_timestamp(position["MetaData"]["time_utc"], datetime.now(timezone.utc))
        last_seen = _last_seen_timestamps.get(mmsi)
        is_newer = last_seen is None or seen > last_seen
        was_known = mmsi in _known_tankers
        if is_newer:
            await _process_message(position)
        static = openwaters_list.static_message(feature)
        if _listed_static.get(mmsi) != static["Message"]:
            _listed_static[mmsi] = static["Message"]
            await _process_message(static)
        if is_newer and mmsi in _known_tankers:  # skipped craft are not counted
            newer += 1
            unknown += not was_known
    return newer, unknown


async def _poll_openwaters_tanker_list():
    """Ask Open Waters for all tankers in our boxes, then wait for the next round."""
    features: list[dict] = []
    async with httpx.AsyncClient(timeout=60) as client:
        for east in (False, True):  # two requests keep each URL short
            features += await openwaters_list.fetch_tankers(
                client,
                settings.OPENWATERS_VESSELS_URL,
                settings.OPENWATERS_API_KEY,
                openwaters_connection_boxes(OPENWATERS_PERSONAL_AREA, east),
            )
    newer, unknown = await _apply_tanker_list(features)
    logger.info(
        f"Open Waters tanker list: {len(features)} tankers, {newer} newer than we had, {unknown} not known before"
    )
    await asyncio.sleep(settings.OPENWATERS_LIST_INTERVAL_SECONDS)


def _normalize_openwaters_event(event: dict) -> Optional[dict]:
    """Normalize an Open Waters /v1/stream event into the AISMessage envelope."""
    frame_type = event.get("type")
    if frame_type and frame_type != "event":
        if frame_type == "error":
            logger.warning(f"Open Waters AIS error frame: {event.get('error', event)}")
        elif frame_type in ("welcome", "ack"):
            logger.info(f"Open Waters AIS {frame_type}: {json.dumps(event, default=str)}")
        return None

    msg_type = event.get("msg_type")
    payload = event.get("message")
    if not msg_type or not isinstance(payload, dict):
        return None

    mmsi = payload.get("UserID") or event.get("mmsi") or 0
    if not mmsi:
        return None

    _source_stats["openwaters"]["messages_received"] += 1
    _source_stats["openwaters"]["last_message_at"] = datetime.now(timezone.utc).isoformat()
    sub_source = event.get("source")
    if sub_source:
        sub_counts = _source_stats["openwaters"]["sub_sources"]
        sub_counts[sub_source] = sub_counts.get(sub_source, 0) + 1
        source_label = f"openwaters:{sub_source}"
    else:
        source_label = "openwaters"

    meta = {
        "MMSI": mmsi,
        "ShipName": (payload.get("Name") or "").strip(),
        "latitude": event.get("lat"),
        "longitude": event.get("lon"),
        "time_utc": event.get("time"),
        "Source": source_label,
    }
    return {
        "MessageType": msg_type,
        "Message": {msg_type: payload},
        "MetaData": meta,
    }


def _fit_chokepoint_boxes(area_limit: Optional[float]) -> list[list[float]]:
    """Select chokepoint bounding boxes that fit within Open Waters' area limit (sq degrees)."""
    all_boxes = [[min_lat, min_lon, max_lat, max_lon] for (min_lat, min_lon, max_lat, max_lon) in openwaters_boxes.CHOKEPOINTS]
    if area_limit is None or area_limit <= 0:
        return all_boxes

    selected = []
    used_area = 0.0
    for box in all_boxes:
        box_area = abs(box[2] - box[0]) * abs(box[3] - box[1])
        if used_area + box_area <= area_limit:
            selected.append(box)
            used_area += box_area

    if not selected:
        # Fallback to core Strait of Hormuz sized to fit tight anonymous limits
        # Center around (26.2, 56.5), e.g., 2.5 x 3.5 = 8.75 sq deg
        core_hormuz = [24.8, 54.8, 27.3, 58.3]
        if 2.5 * 3.5 <= area_limit:
            selected.append(core_hormuz)
        else:
            side = max(0.5, (area_limit * 0.9) ** 0.5)
            selected.append([26.2 - side / 2, 56.5 - side / 2, 26.2 + side / 2, 56.5 + side / 2])

    return selected


# Room around a port's zones, so ships are still heard as they arrive and leave
OPENWATERS_PORT_MARGIN_DEG = 0.1


def _box_area(box) -> float:
    return abs(box[2] - box[0]) * abs(box[3] - box[1])


def _inside(box, outer) -> bool:
    return outer[0] <= box[0] and outer[1] <= box[1] and box[2] <= outer[2] and box[3] <= outer[3]


def fit_openwaters_boxes(area_limit: Optional[float]) -> list[list[float]]:
    """Chokepoints, then ports, then other places tankers are heard, as far as the area limit allows."""
    selected = _fit_chokepoint_boxes(area_limit)
    room = float("inf") if area_limit is None or area_limit <= 0 else area_limit - sum(map(_box_area, selected))
    for box in [*port_zone_boxes(OPENWATERS_PORT_MARGIN_DEG), *openwaters_boxes.TANKER_AREAS]:
        if _box_area(box) <= room and not any(_inside(box, chosen) for chosen in selected):
            selected.append(list(box))
            room -= _box_area(box)
    return selected


# Each connection has its own message limit, so the boxes are shared between two.
# West and east of this longitude carry about the same traffic.
OPENWATERS_SPLIT_LONGITUDE = 7.0


def openwaters_connection_boxes(area_limit: Optional[float], east: bool) -> list[list[float]]:
    """The boxes of one of the two connections; together they are fit_openwaters_boxes."""
    return [
        box
        for box in fit_openwaters_boxes(area_limit)
        if ((box[1] + box[3]) / 2 >= OPENWATERS_SPLIT_LONGITUDE) == east
    ]


async def _connect_and_consume_openwaters(east: bool):
    """Connect to Open Waters AIS /v1/stream WebSocket and consume one half of the boxes."""
    ws_url = settings.OPENWATERS_WS_URL
    if settings.OPENWATERS_API_KEY:
        sep = "&" if "?" in ws_url else "?"
        ws_url = f"{ws_url}{sep}key={settings.OPENWATERS_API_KEY}"

    logger.info(f"Connecting to Open Waters AIS at {settings.OPENWATERS_WS_URL}...")
    async with websockets.connect(
        ws_url,
        open_timeout=30,
    ) as ws:
        area_limit = None
        try:
            first_raw = await asyncio.wait_for(ws.recv(), timeout=10)
            first_event = json.loads(first_raw)
            _normalize_openwaters_event(first_event)
            if first_event.get("type") == "welcome":
                area_limit = (first_event.get("limits") or {}).get("area")
        except Exception as e:
            logger.debug(f"Open Waters initial welcome check skipped: {e}")

        fitted = fit_openwaters_boxes(area_limit)
        wanted = fit_openwaters_boxes(None)
        if len(fitted) < len(wanted):
            logger.warning(
                f"Open Waters area limit is {area_limit} sq°; subscribing to {len(fitted)}/{len(wanted)} "
                f"boxes (chokepoints first). A higher OPENWATERS_API_KEY tier covers every port."
            )

        boxes = openwaters_connection_boxes(area_limit, east)
        if not boxes:  # a very small area limit leaves one side with nothing to ask for
            await asyncio.sleep(3600)
            return

        subscribe_msg = {
            "type": "subscribe",
            "bbox": boxes,
            "snapshot": True,
        }
        await ws.send(json.dumps(subscribe_msg))
        logger.info(f"✅ Connected to Open Waters AIS — subscribed to {len(boxes)} bounding box(es)")

        async for raw_msg in _messages(ws, "openwaters"):
            try:
                event = json.loads(raw_msg)
                msg = _normalize_openwaters_event(event)
                if msg is not None:
                    await _process_message(msg)
            except json.JSONDecodeError:
                logger.warning("Invalid JSON from Open Waters AIS")
            except Exception as e:
                logger.error(f"Error processing Open Waters AIS message: {e}")


def _is_geographically_plausible_match(
    cand_mmsi: int,
    lat: float,
    lon: float,
    rec_ts: datetime,
) -> tuple[bool, float]:
    """Reject cross-ocean name collisions (e.g. Rotterdam ALMIRA vs Hormuz ALMIRA)."""
    tp = _last_trusted_positions.get(cand_mmsi)
    if not tp or tp.get("lat") is None or tp.get("lon") is None or tp.get("time") is None:
        return True, float("inf")
    dist_km = haversine_km(tp["lat"], tp["lon"], lat, lon)
    dt_hours = abs((_ensure_utc(rec_ts) - _ensure_utc(tp["time"])).total_seconds()) / 3600.0
    max_km = max(150.0, min(dt_hours * 30.0, 3500.0))
    return dist_km <= max_km, dist_km


# Radius (km) within which a same-name, length-compatible hormuz.now record and a known real
# vessel are treated as the same hull. Matches the audit's `close_enough` threshold.
HORMUZ_SAME_HULL_RADIUS_KM = 2.0


def _reconcile_retired_synthetics_in_caches(retired_mmsis: set[int]) -> int:
    """Drop synthetic MMSIs retired by the scheduler audit from this process's caches."""
    dropped = 0
    for mmsi in retired_mmsis:
        if not is_synthetic_mmsi(mmsi):
            continue
        if mmsi in _last_trusted_positions or mmsi in _known_tankers:
            _unregister_mmsi_from_caches(mmsi)
            _known_tankers.discard(mmsi)
            dropped += 1
    return dropped


async def _sync_retired_synthetics_from_db() -> int:
    """Cross-process sync: the scheduler audit retires synthetics by clearing their position in
    Postgres; this process holds its own caches, so drop any cached synthetic whose DB row is
    now unpositioned. Otherwise ingestion keeps re-positioning the retired duplicate."""
    cached = [m for m in _last_trusted_positions if is_synthetic_mmsi(m)]
    if not cached:
        return 0
    async with async_session() as session:
        rows = await session.execute(
            select(Vessel.mmsi).where(Vessel.mmsi.in_(cached), Vessel.last_lat.is_(None))
        )
        retired = {r[0] for r in rows.all()}
    return _reconcile_retired_synthetics_in_caches(retired)


def _resolve_hormuz_mmsi(
    rec: dict,
    hormuz_real_grid: dict[tuple[int, int], list[tuple[int, float, float, datetime]]],
) -> int:
    """Resolve a hormuz.now record to its real ITU MMSI when safely verifiable, else synthetic 990M+."""
    name = rec.get("name")
    norm_name = normalize_vessel_name(name)
    rec_lat = rec["lat"]
    rec_lon = rec["lon"]
    rec_ts = rec.get("timestamp") or datetime.now(timezone.utc)
    rec_len = rec.get("length")
    rec_dwt = rec.get("dwt")
    rec_flag = normalize_flag_code(rec.get("flag"))

    if norm_name:
        raw_cands = _vessel_name_to_mmsi.get(norm_name)
        if raw_cands is not None:
            cands = [raw_cands] if isinstance(raw_cands, int) else list(raw_cands)
            best_mmsi: Optional[int] = None
            best_rank: Optional[tuple[int, int, float, int]] = None
            for cand in cands:
                if is_synthetic_mmsi(cand):
                    continue
                mid_match = is_mmsi_flag_compatible(cand, rec_flag)
                tp = _last_trusted_positions.get(cand)
                tp_source = tp.get("source") if tp else None
                has_real_ais = (cand in _last_real_ais_positions) or (
                    tp_source is not None and tp_source != "hormuz_now"
                )
                geo_ok, dist_km = _is_geographically_plausible_match(cand, rec_lat, rec_lon, rec_ts)
                if not geo_ok:
                    continue
                if dist_km == float("inf") and not (rec_flag and mid_match):
                    continue  # Many ships share a name, so without a position the flags must agree
                if dist_km > HORMUZ_SAME_HULL_RADIUS_KM and contradicts_hull(
                    rec_dwt, _known_lengths.get(cand), _known_beams.get(cand)
                ):
                    continue
                if not mid_match:
                    # Same hull despite a flag/MID disagreement (flags of convenience, stale feed
                    # flags): either corroborated by real AIS within 5 km, or co-located within
                    # the audit's duplicate radius with a tight length match. This mirrors
                    # vessel_dedup_audit._match_synthetic_to_real so ingestion never creates a
                    # synthetic twin that the audit would immediately have to retire.
                    real_ais_match = (
                        has_real_ais
                        and dist_km <= 5.0
                        and are_lengths_compatible(rec_len, _known_lengths.get(cand))
                    )
                    colocated_match = dist_km <= HORMUZ_SAME_HULL_RADIUS_KM and are_lengths_compatible(
                        rec_len,
                        _known_lengths.get(cand),
                        min_tol_m=15.0,
                        rel_tol=0.15,
                    )
                    if not (real_ais_match or colocated_match):
                        continue
                known_len = _known_lengths.get(cand)
                known_beam = _known_beams.get(cand)
                known_beam_corrupted = (
                    known_len is not None
                    and known_beam is not None
                    and not is_plausible_tanker_aspect_ratio(known_len, known_beam)
                )
                if (
                    rec_len is not None
                    and known_beam is not None
                    and not known_beam_corrupted
                    and not dist_km <= HORMUZ_SAME_HULL_RADIUS_KM
                ):
                    if not is_plausible_tanker_aspect_ratio(rec_len, known_beam):
                        continue
                if not are_lengths_compatible(rec_len, known_len):
                    known_dwt = _known_dwts.get(cand)
                    dwt_ok = (
                        known_dwt is None
                        or rec_dwt is None
                        or rec_dwt <= 0
                        or known_dwt <= 0
                        or abs(rec_dwt - known_dwt) <= max(500.0, 0.15 * max(rec_dwt, known_dwt))
                    )
                    if not (dist_km <= HORMUZ_SAME_HULL_RADIUS_KM and dwt_ok):
                        continue
                rank = (0 if has_real_ais else 1, 0 if mid_match else 1, dist_km, cand)
                if best_rank is None or rank < best_rank:
                    best_rank = rank
                    best_mmsi = cand
            if best_mmsi is not None:
                return best_mmsi

    # Spatial fallback (<=150m & <=30min & compatible hull/MID): merge unnamed or verified same-hull targets
    lat_idx = int(rec_lat * 100)
    lon_idx = int(rec_lon * 100)
    synth_probe = synthetic_mmsi_for_hormuz_id(rec["ext_id"])
    best_spatial_mmsi: Optional[int] = None
    best_spatial_dist = float("inf")
    for dlat in (-1, 0, 1):
        for dlon in (-1, 0, 1):
            for real_mmsi, rlat, rlon, rts in hormuz_real_grid.get((lat_idx + dlat, lon_idx + dlon), ()):
                if abs((_ensure_utc(rec_ts) - _ensure_utc(rts)).total_seconds()) > 1800:
                    continue
                dist_km = haversine_km(rec_lat, rec_lon, rlat, rlon)
                if dist_km > 0.15:
                    continue
                real_name = _real_mmsi_names.get(real_mmsi)
                if rec_flag and not real_name and not is_mmsi_flag_compatible(real_mmsi, rec_flag):
                    continue
                known_len = _known_lengths.get(real_mmsi)
                if not are_lengths_compatible(rec_len, known_len, min_tol_m=15.0, rel_tol=0.15) and not would_correct(
                    known_len,
                    _known_beams.get(real_mmsi),
                    rec_len,
                    None,
                    _known_dwts.get(real_mmsi) or rec_dwt,
                ):
                    continue
                if real_name and name and not are_likely_same_vessel(
                    synth_probe,
                    real_mmsi,
                    name_a=name,
                    name_b=real_name,
                    length_a=rec_len,
                    length_b=known_len,
                    dwt_a=rec_dwt,
                    dwt_b=_known_dwts.get(real_mmsi),
                    flag_a=rec_flag,
                    flag_b=_known_flags.get(real_mmsi),
                ):
                    continue
                if dist_km < best_spatial_dist:
                    best_spatial_dist = dist_km
                    best_spatial_mmsi = real_mmsi

    if best_spatial_mmsi is not None:
        return best_spatial_mmsi

    # Pass 3: Reuse an existing synthetic 990M+ MMSI when ext_id rotates for the same tanker (e.g. NEEMO)
    if synth_probe not in _last_trusted_positions and norm_name:
        raw_syn_cands = _synthetic_name_to_mmsi.get(norm_name)
        if raw_syn_cands is not None:
            syn_cands = [raw_syn_cands] if isinstance(raw_syn_cands, int) else list(raw_syn_cands)
            best_syn: Optional[int] = None
            best_syn_dist = float("inf")
            for syn_cand in syn_cands:
                if not is_synthetic_mmsi(syn_cand):
                    continue
                known_flag = normalize_flag_code(_known_flags.get(syn_cand))
                if rec_flag and known_flag and rec_flag != known_flag:
                    continue
                if not are_lengths_compatible(rec_len, _known_lengths.get(syn_cand)):
                    continue
                tp = _last_trusted_positions.get(syn_cand)
                if tp and tp.get("lat") is not None and tp.get("lon") is not None and tp.get("time") is not None:
                    dist_km = haversine_km(tp["lat"], tp["lon"], rec_lat, rec_lon)
                    dt_hours = abs((_ensure_utc(rec_ts) - _ensure_utc(tp["time"])).total_seconds()) / 3600.0
                    max_km = max(150.0, min(dt_hours * 30.0, 1500.0))
                    if dist_km > max_km:
                        continue
                else:
                    dist_km = float("inf")
                if best_syn is None or dist_km < best_syn_dist:
                    best_syn = syn_cand
                    best_syn_dist = dist_km
            if best_syn is not None:
                return best_syn

    return synth_probe


def _set_feed_tanker_type(v_data: dict, rec: dict) -> None:
    """Take the tanker type from the feed's own wording; the writer never lets it replace a better source."""
    if rec.get("tanker_type"):
        v_data["tanker_type"], v_data["tanker_type_source"] = rec["tanker_type"], SOURCE_HORMUZ_NOW


async def _ingest_hormuz_now_snapshot(tankers: list[dict]) -> None:
    """Ingest a batch of tanker rows from hormuz.now into the shared AIS pipeline."""
    now_iso = datetime.now(timezone.utc).isoformat()
    _source_stats["hormuz_now"]["messages_received"] += len(tankers)
    _source_stats["hormuz_now"]["last_message_at"] = now_iso

    try:
        await _sync_retired_synthetics_from_db()
    except Exception as e:
        logger.warning(f"Retired-synthetic cache sync failed: {e}")

    hormuz_real_grid: dict[tuple[int, int], list[tuple[int, float, float, datetime]]] = {}
    for r_mmsi, tp in list(_last_trusted_positions.items()):
        if is_synthetic_mmsi(r_mmsi):
            continue
        if tp.get("source") == "hormuz_now":
            continue
        rlat = tp.get("lat")
        rlon = tp.get("lon")
        rts = tp.get("time")
        if rlat is None or rlon is None or rts is None:
            continue
        if 23.0 <= rlat <= 29.5 and 53.0 <= rlon <= 60.0:
            hormuz_real_grid.setdefault((int(rlat * 100), int(rlon * 100)), []).append(
                (r_mmsi, float(rlat), float(rlon), rts)
            )

    for rec in tankers:
        if is_small_barge_or_harbor_craft(rec.get("length"), rec.get("dwt")):
            continue

        name = rec.get("name")
        mmsi = _resolve_hormuz_mmsi(rec, hormuz_real_grid)

        if mmsi in _known_short_vessels:
            continue

        rec_flag = normalize_flag_code(rec.get("flag"))
        rec_ts = rec.get("timestamp") or datetime.now(timezone.utc)

        if not is_synthetic_mmsi(mmsi):
            # Retire any prior synthetic ghost superseded once a real MMSI becomes active
            norm_name = normalize_vessel_name(name)
            synth_probe = synthetic_mmsi_for_hormuz_id(rec["ext_id"])
            syn_to_check = set(_synthetic_name_to_mmsi.get(norm_name, ())) if norm_name else set()
            if is_synthetic_mmsi(synth_probe):
                syn_to_check.add(synth_probe)
            for syn_cand in list(syn_to_check):
                if not is_synthetic_mmsi(syn_cand):
                    continue
                in_trusted = syn_cand in _last_trusted_positions
                in_whitelist = (syn_cand == synth_probe) and (syn_cand in _known_tankers)
                if not (in_trusted or in_whitelist):
                    continue
                known_syn_flag = normalize_flag_code(_known_flags.get(syn_cand))
                if rec_flag and known_syn_flag and rec_flag != known_syn_flag:
                    continue
                if not are_lengths_compatible(rec.get("length"), _known_lengths.get(syn_cand)):
                    continue
                tp_syn = _last_trusted_positions.get(syn_cand)
                if (
                    tp_syn
                    and tp_syn.get("lat") is not None
                    and tp_syn.get("lon") is not None
                    and tp_syn.get("time") is not None
                ):
                    dist_km = haversine_km(tp_syn["lat"], tp_syn["lon"], rec["lat"], rec["lon"])
                    dt_hours = abs((_ensure_utc(rec_ts) - _ensure_utc(tp_syn["time"])).total_seconds()) / 3600.0
                    if dist_km > max(150.0, min(dt_hours * 30.0, 1500.0)):
                        continue
                _unregister_mmsi_from_caches(syn_cand)
                _known_tankers.discard(syn_cand)
                async with _batch_lock:
                    _vessel_batch.pop(syn_cand, None)
                    _retire_vessel_mmsis.add(syn_cand)

            was_length_known = mmsi in _known_lengths
            # The feed's deadweight replaces our guess, never a sourced value
            feed_dwt = rec.get("dwt") if mmsi not in _sourced_dwts else None
            if (
                not feed_dwt
                or not is_mmsi_flag_compatible(mmsi, rec.get("flag"))
                or dwt_fit(_known_lengths.get(mmsi), _known_beams.get(mmsi), feed_dwt) is False
            ):
                feed_dwt = None
            if feed_dwt:
                _known_dwts[mmsi] = feed_dwt
                _sourced_dwts.add(mmsi)
            known_len_before = _known_lengths.get(mmsi)
            length_corrected = False
            if (
                rec.get("length") is not None
                and rec["length"] > 0
                and known_len_before is not None
            ):
                # Feed polls are frequent, so only a deadweight-backed correction may replace a known length.
                length_corrected = would_correct(
                    known_len_before,
                    _known_beams.get(mmsi),
                    rec["length"],
                    None,
                    _known_dwts.get(mmsi) or rec.get("dwt"),
                )
                if length_corrected:
                    logger.warning(
                        "Correcting length for MMSI %s from %.0f m to %.0f m (fits deadweight)",
                        mmsi, known_len_before, rec["length"],
                    )
                    _known_lengths[mmsi] = rec["length"]
            if rec.get("length") is not None and rec["length"] > 0:
                _known_lengths.setdefault(mmsi, rec["length"])

            mid_flag = flag_from_mmsi(mmsi)
            async with _batch_lock:
                v_data = _vessel_batch.setdefault(mmsi, {"mmsi": mmsi})
                _set_feed_tanker_type(v_data, rec)
                if name and not v_data.get("name"):
                    v_data["name"] = name
                if mid_flag:
                    if mmsi not in _known_flags and not v_data.get("flag"):
                        v_data["flag"] = mid_flag
                        _known_flags[mmsi] = mid_flag
                elif rec_flag and not v_data.get("flag"):
                    v_data["flag"] = rec_flag
                    _known_flags.setdefault(mmsi, rec_flag)
                if (
                    (not was_length_known or length_corrected)
                    and rec.get("length") is not None
                    and v_data.get("length") is None
                ):
                    v_data["length"] = rec["length"]
                if feed_dwt:
                    v_data["dwt"], v_data["dwt_source"] = feed_dwt, DWT_SOURCE_HORMUZ_NOW
                if rec.get("destination") and not v_data.get("destination"):
                    v_data["destination"] = rec["destination"]
        else:
            _register_synthetic_vessel_name(name, mmsi)
            if rec_flag:
                _known_flags[mmsi] = rec_flag
            if rec.get("dwt") is not None and rec["dwt"] > 0:
                _known_dwts[mmsi] = rec["dwt"]
            if rec.get("length") is not None and rec["length"] > 0:
                _known_lengths.setdefault(mmsi, rec["length"])

            async with _batch_lock:
                v_data = _vessel_batch.setdefault(mmsi, {"mmsi": mmsi})
                _set_feed_tanker_type(v_data, rec)
                if name and not v_data.get("name"):
                    v_data["name"] = name
                if rec.get("flag") and not v_data.get("flag"):
                    v_data["flag"] = rec["flag"]
                if rec.get("length") is not None and v_data.get("length") is None:
                    v_data["length"] = rec["length"]
                if rec.get("dwt") is not None and v_data.get("dwt") is None:
                    v_data["dwt"], v_data["dwt_source"] = rec["dwt"], DWT_SOURCE_HORMUZ_NOW
                if rec.get("destination") and not v_data.get("destination"):
                    v_data["destination"] = rec["destination"]

        msg = {
            "MessageType": "PositionReport",
            "Message": {
                "PositionReport": {
                    "UserID": mmsi,
                    "Latitude": rec["lat"],
                    "Longitude": rec["lon"],
                    "Sog": rec.get("speed"),
                    "Cog": rec.get("course"),
                    "TrueHeading": rec.get("heading"),
                }
            },
            "MetaData": {
                "MMSI": mmsi,
                "ShipName": name or "",
                "ShipType": rec.get("ship_type", 80),
                "time_utc": rec["timestamp"].isoformat(),
                "Source": "hormuz_now",
            },
        }
        await _handle_position_report(msg, "PositionReport")


async def _poll_and_consume_hormuz_now():
    """Poll hormuz.now live snapshot and feed Strait of Hormuz tankers into AIS pipeline."""
    await poll_hormuz_now_forever(_ingest_hormuz_now_snapshot)


def _counting_consumer(source: str):
    async def consume(msg: AISMessage):
        stats = _source_stats[source]
        stats["messages_received"] += 1
        stats["last_message_at"] = datetime.now(timezone.utc).isoformat()
        await _process_message(msg)

    return consume


_consume_digitraffic = _counting_consumer("digitraffic")
_consume_barentswatch = _counting_consumer("barentswatch")


async def _poll_and_consume_digitraffic():
    """Poll the Finnish Digitraffic open AIS feed and feed its tankers into the AIS pipeline."""
    await poll_digitraffic_forever(
        _consume_digitraffic,
        settings.DIGITRAFFIC_BASE_URL,
        float(settings.DIGITRAFFIC_POLL_SECONDS),
    )


async def _poll_and_consume_barentswatch():
    """Poll the Norwegian open AIS feed (BarentsWatch) and feed its tankers into the AIS pipeline."""
    try:
        await poll_barentswatch_forever(
            _consume_barentswatch,
            settings.BARENTSWATCH_CLIENT_ID,
            settings.BARENTSWATCH_CLIENT_SECRET,
            settings.BARENTSWATCH_LIVE_URL,
            float(settings.BARENTSWATCH_POLL_SECONDS),
        )
    except BarentsWatchAuthError as e:
        logger.error(f"{e}. Stopping the BarentsWatch feed until the configuration is updated.")
        await asyncio.Event().wait()  # don't hammer the token endpoint with bad credentials


async def _process_message(msg: AISMessage):
    """Process an incoming AIS message."""
    msg_type = msg.get("MessageType")

    # Log full structure once per message type so we can see all available fields
    if msg_type and msg_type not in _logged_structures:
        _logged_structures.add(msg_type)
        logger.info(f"\n{'='*60}\nFIRST {msg_type} structure:\n{json.dumps(msg, indent=2, default=str)}\n{'='*60}")

    if msg_type in POSITION_MSG_TYPES:
        await _handle_position_report(msg, msg_type)
    elif msg_type in STATIC_MSG_TYPES:
        await _handle_static_data(msg, msg_type)


async def _handle_position_report(msg: AISMessage, pos_key: str = "PositionReport"):
    """Handle an AIS position report — insert position and update vessel."""
    meta: Optional[AISMetaData] = msg.get("MetaData")
    position: Optional[AISPositionReport] = msg.get("Message", {}).get(pos_key)
    if not position or not meta:
        return

    mmsi = int(meta.get("MMSI") or position.get("UserID") or 0)
    if mmsi == 0:
        return

    # Check inline dimensions on ExtendedClassBPositionReport if present
    pos_len, pos_beam = _extract_dimensions(position.get("Dimension"))
    if is_small_barge_or_harbor_craft(pos_len, _known_dwts.get(mmsi), pos_beam):
        was_whitelisted = mmsi in _known_tankers
        _known_tankers.discard(mmsi)
        if len(_known_short_vessels) < MAX_KNOWN_NON_TANKERS:
            _known_short_vessels.add(mmsi)
        _pending_positions.pop(mmsi, None)
        async with _batch_lock:
            _vessel_batch.pop(mmsi, None)
            if was_whitelisted:
                _short_vessel_dim_updates[mmsi] = {
                    "mmsi": mmsi,
                    "length": pos_len,
                    "beam": pos_beam,
                }
        return
    elif pos_len is not None and pos_len > 0:
        _known_short_vessels.discard(mmsi)
        async with _batch_lock:
            _short_vessel_dim_updates.pop(mmsi, None)

    if mmsi in _known_short_vessels:
        return

    # Extract ship type from metadata or ExtendedClassBPositionReport if available
    ship_type = meta.get("ShipType", None)
    if ship_type is None:
        ship_type = position.get("Type", None)

    # ── Tanker Whitelist & Pending Buffer ──
    if mmsi in _known_non_tankers:
        if ship_type is not None and ship_type in TANKER_TYPES:
            _known_non_tankers.discard(mmsi)
            _known_tankers.add(mmsi)
        else:
            return

    if mmsi not in _known_tankers:
        if ship_type is not None and ship_type in TANKER_TYPES:
            _known_tankers.add(mmsi)
            logger.info(f"Added new tanker to whitelist from position data: MMSI {mmsi}")
        elif ship_type is not None:
            if len(_known_non_tankers) < MAX_KNOWN_NON_TANKERS:
                _known_non_tankers.add(mmsi)
            _pending_positions.pop(mmsi, None)
            return
        else:
            # ShipType not yet known — buffer latest position until ShipStaticData arrives
            if mmsi not in _pending_positions and len(_pending_positions) >= MAX_PENDING_POSITIONS:
                oldest_mmsi = next(iter(_pending_positions))
                _pending_positions.pop(oldest_mmsi, None)
            _pending_positions[mmsi] = (msg, pos_key)
            return
    elif ship_type is not None and ship_type not in TANKER_TYPES:
        # Edge case: It was in our whitelist but is now reporting as a non-tanker
        _known_tankers.discard(mmsi)
        if len(_known_non_tankers) < MAX_KNOWN_NON_TANKERS:
            _known_non_tankers.add(mmsi)
        logger.info(f"Removed MMSI {mmsi} from whitelist (type changed to {ship_type})")
        return

    source = meta.get("Source")
    if not source:
        provider = None
    elif source.startswith("openwaters"):
        provider = "openwaters"
    elif source == "hormuz_now":
        provider = "hormuz_now"
    elif source in _source_stats:
        provider = source
    else:
        provider = "aisstream"

    if position.get("Valid") is False:
        if provider:
            _source_stats[provider]["dropped_glitches"] += 1
        return

    lat = position.get("Latitude")
    lon = position.get("Longitude")
    speed = known_speed(position.get("Sog", None))  # Speed over ground, from every feed
    course = position.get("Cog", None)  # Course over ground
    heading = position.get("TrueHeading", None)
    nav_status = position.get("NavigationalStatus", None)

    # Validate coordinates (rejects None, NaN/Inf, out-of-range, and Null Island (0, 0))
    if not is_valid_coordinate(lat, lon):
        if provider:
            _source_stats[provider]["dropped_glitches"] += 1
        return

    now = datetime.now(timezone.utc)
    timestamp = _parse_ais_timestamp(meta.get("time_utc", None), now)

    echo_of = _twin_echo_of(mmsi, meta.get("ShipName"), lat, lon, timestamp)
    if echo_of is not None:
        first = mmsi not in _suppressed_twin_positions
        _suppressed_twin_positions[mmsi] = _suppressed_twin_positions.get(mmsi, 0) + 1
        if first:
            logger.info(f"Ignoring MMSI {mmsi}: echo of {echo_of} (same name, no IMO, same position)")
        return

    # Drop stale/out-of-order positions (e.g. delayed duplicate from a slower feed)
    last_seen_ts = _last_seen_timestamps.get(mmsi)
    if last_seen_ts and timestamp < last_seen_ts:
        return

    # ── Teleport / GPS-Spoofing Guard (before throttle so glitches never bypass 30-min save) ──
    trusted = _last_trusted_positions.get(mmsi)
    if trusted is not None:
        if is_plausible_move(trusted["lat"], trusted["lon"], trusted["time"], lat, lon, timestamp):
            _suspect_positions.pop(mmsi, None)
            _last_trusted_positions[mmsi] = {
                "lat": lat,
                "lon": lon,
                "time": timestamp,
                "source": source,
            }
        else:
            suspects = _suspect_positions.get(mmsi, [])
            if suspects and is_plausible_move(
                suspects[-1]["lat"], suspects[-1]["lon"], suspects[-1]["time"], lat, lon, timestamp
            ):
                suspects.append({"lat": lat, "lon": lon, "time": timestamp})
            else:
                suspects = [{"lat": lat, "lon": lon, "time": timestamp}]

            if len(suspects) >= SUSPECT_POSITION_QUORUM:
                # 3 consecutive consistent reports confirm real relocation / recovery from bad DB anchor
                logger.info(
                    f"Position quorum reached for MMSI {mmsi}: relocating from "
                    f"({trusted['lat']:.4f}, {trusted['lon']:.4f}) to ({lat:.4f}, {lon:.4f})"
                )
                _last_trusted_positions[mmsi] = {
                    "lat": lat,
                    "lon": lon,
                    "time": timestamp,
                    "source": source,
                }
                _suspect_positions.pop(mmsi, None)
            else:
                _suspect_positions[mmsi] = suspects
                if provider:
                    _source_stats[provider]["dropped_glitches"] += 1
                dist_km = haversine_km(trusted["lat"], trusted["lon"], lat, lon)
                dt_sec = (timestamp - trusted["time"]).total_seconds()
                logger.debug(
                    f"Dropped implausible jump for MMSI {mmsi} ({source}): "
                    f"({trusted['lat']:.4f}, {trusted['lon']:.4f}) -> ({lat:.4f}, {lon:.4f}) "
                    f"({dist_km:.1f} km in {dt_sec:.0f}s; suspect {len(suspects)}/{SUSPECT_POSITION_QUORUM})"
                )
                return
    else:
        _last_trusted_positions[mmsi] = {
            "lat": lat,
            "lon": lon,
            "time": timestamp,
            "source": source,
        }

    _last_seen_timestamps[mmsi] = timestamp
    if source and source != "hormuz_now" and not is_synthetic_mmsi(mmsi):
        _last_real_ais_positions[mmsi] = {
            "lat": lat,
            "lon": lon,
            "time": timestamp,
            "source": source,
        }

    # ── Smart Position Save Logic ──
    last_saved = _last_saved_positions.get(mmsi)
    save_position = False

    if not last_saved:
        save_position = True
    else:
        time_diff = (timestamp - last_saved["time"]).total_seconds() / 60.0
        dist_km = haversine_km(last_saved["lat"], last_saved["lon"], lat, lon)

        # Save if moved more than 10km or more than 30 minutes have passed
        if dist_km > 10.0 or time_diff > 30.0 or time_diff < 0: # time_diff < 0 handles clock skew/resets
            save_position = True

    bow = bow_direction(heading, course, speed)
    # Throttle DB updates to vessels table (update when position is saved or at least every 60s)
    last_v_update = _last_vessel_db_updates.get(mmsi)
    should_update_vessel_db = (
        save_position
        or not last_v_update
        or (timestamp - last_v_update).total_seconds() >= 60.0
        or (timestamp - last_v_update).total_seconds() < 0
    )

    if provider:
        _source_stats[provider]["tanker_positions"] += 1

    if should_update_vessel_db:
        async with _batch_lock:
            v_data = _vessel_batch.setdefault(mmsi, {"mmsi": mmsi})
            v_data["last_seen"] = timestamp
            v_data["last_lat"] = lat
            v_data["last_lon"] = lon
            v_data["last_speed"] = speed
            v_data["last_course"] = course
            if bow is not None:  # A stopped ship without a heading keeps its last known direction
                v_data["last_heading"] = bow
            if source:
                v_data["last_source"] = source[:64]
            name_val = meta.get("ShipName", "").strip()
            if name_val:
                v_data["name"] = name_val
            if ship_type is not None:
                v_data["ship_type"] = ship_type
        _last_vessel_db_updates[mmsi] = timestamp

    if save_position:
        async with _batch_lock:
            _position_batch.append({
                "time": timestamp,
                "mmsi": mmsi,
                "latitude": lat,
                "longitude": lon,
                "speed": speed,
                "course": course,
                "heading": heading,
                "nav_status": nav_status,
                "draft": _known_drafts.get(mmsi),
                "source": source[:64] if source else None,
            })
        _last_saved_positions[mmsi] = {"lat": lat, "lon": lon, "time": timestamp}

    # logger.debug(f"Position: MMSI={mmsi} lat={lat:.4f} lon={lon:.4f} speed={speed}")

    # ── UI Trail Update Logic (Every 1 minute) ──
    last_ui_time = _last_ui_updates.get(mmsi)
    update_ui_trail = False
    
    if not last_ui_time or (timestamp - last_ui_time).total_seconds() >= 60:
        update_ui_trail = True
        _last_ui_updates[mmsi] = timestamp

    # Broadcast position update to websocket clients
    await manager.broadcast({
        "type": "POSITION_UPDATE",
        "mmsi": mmsi,
        "name": meta.get("ShipName", "").strip() or None,
        "lat": lat,
        "lon": lon,
        "speed": speed,
        "course": course,
        "heading": bow,
        "nav_status": nav_status,
        "source": source,
        "timestamp": timestamp.isoformat(),
        "update_ui_trail": update_ui_trail
    })

def parse_ais_eta(eta_data: dict, now: Optional[datetime] = None) -> Optional[datetime]:
    """Parse AIS ShipStaticData Eta dict into a UTC datetime using closest-year rollover.

    AIS ETA omits the year and uses Month=0/Day=0 for 'not available',
    Hour=24 for 'not available', and Minute=60 for 'not available'.
    Picking the candidate year in {now.year - 1, now.year, now.year + 1} closest to ``now``
    prevents slightly overdue ETAs across a month boundary from jumping +1 year ahead.
    """
    if not isinstance(eta_data, dict):
        return None
    try:
        month = int(eta_data.get("Month") or 0)
        day = int(eta_data.get("Day") or 0)
        hour = int(eta_data.get("Hour") or 0)
        minute = int(eta_data.get("Minute") or 0)
    except (ValueError, TypeError):
        return None

    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None

    hour = 0 if hour >= 24 else max(0, hour)
    minute = 0 if minute >= 60 else max(0, minute)
    ref = now or datetime.now(timezone.utc)

    candidates: list[datetime] = []
    for yr in (ref.year - 1, ref.year, ref.year + 1):
        try:
            candidates.append(datetime(yr, month, day, hour, minute, tzinfo=timezone.utc))
        except ValueError:
            continue
    if not candidates:
        return None
    return min(candidates, key=lambda dt: abs((dt - ref).total_seconds()))


async def _handle_static_data(msg: AISMessage, static_key: str = "ShipStaticData"):
    """Handle AIS static/voyage data — update vessel registry."""
    meta: Optional[AISMetaData] = msg.get("MetaData")
    static: Optional[dict] = msg.get("Message", {}).get(static_key)
    if not static or not meta:
        return

    mmsi = int(meta.get("MMSI") or static.get("UserID") or 0)
    if mmsi == 0:
        return

    # Support both ShipStaticData (Msg 5) and StaticDataReport (Msg 24)
    report_a = static.get("ReportA") or {}
    report_b = static.get("ReportB") or {}
    ship_type = static.get("Type", None)
    if ship_type is None and isinstance(report_b, dict):
        ship_type = report_b.get("ShipType", None)

    dimension = static.get("Dimension") or (report_b.get("Dimension") if isinstance(report_b, dict) else None) or {}
    length, beam = _extract_dimensions(dimension)

    # Filter out small harbor launches / slop boats / barges (<MIN_TANKER_LENGTH_M)
    if is_small_barge_or_harbor_craft(length, _known_dwts.get(mmsi), beam):
        was_whitelisted = mmsi in _known_tankers
        _known_tankers.discard(mmsi)
        if len(_known_short_vessels) < MAX_KNOWN_NON_TANKERS:
            _known_short_vessels.add(mmsi)
        _pending_positions.pop(mmsi, None)
        async with _batch_lock:
            _vessel_batch.pop(mmsi, None)
            if was_whitelisted:
                _short_vessel_dim_updates[mmsi] = {
                    "mmsi": mmsi,
                    "length": length,
                    "beam": beam,
                }
        if was_whitelisted:
            logger.info(f"Removed MMSI {mmsi} from whitelist (short vessel: length={length}m, beam={beam}m)")
        return
    elif length is not None and length > 0:
        # Vessel reported a valid commercial length (>= threshold or swapped beam) -> allow recovery
        _known_short_vessels.discard(mmsi)
        async with _batch_lock:
            _short_vessel_dim_updates.pop(mmsi, None)
    elif mmsi in _known_short_vessels:
        # Static report without dimensions (e.g. Msg 24 Part A) for an already-known short vessel
        return

    newly_confirmed_tanker = False

    # Strictly process only tankers (types 80-89)
    if ship_type is not None:
        if ship_type not in TANKER_TYPES:
            if mmsi in _known_tankers:
                _known_tankers.discard(mmsi)
                logger.info(f"Removed MMSI {mmsi} from whitelist (static data confirmed type {ship_type})")
            if len(_known_non_tankers) < MAX_KNOWN_NON_TANKERS:
                _known_non_tankers.add(mmsi)
            _pending_positions.pop(mmsi, None)
            return
        _known_non_tankers.discard(mmsi)
        if mmsi not in _known_tankers:
            _known_tankers.add(mmsi)
            newly_confirmed_tanker = True
            logger.info(f"Added new tanker to whitelist from static data: MMSI {mmsi}")
    elif mmsi not in _known_tankers:
        # Static data has no ship_type (e.g. Msg 24 Part A only) and vessel is not a known tanker -> ignore
        return

    if length is not None or beam is not None:
        dim_decision = _dimension_guard.evaluate(
            mmsi,
            _known_lengths.get(mmsi),
            _known_beams.get(mmsi),
            length,
            beam,
            _known_dwts.get(mmsi),
        )
        if not dim_decision.accept and dim_decision.reason != "no_new_value":
            logger.warning(
                "Ignoring conflicting static dimensions for MMSI %s: new %sx%s m vs known %sx%s m (%s)",
                mmsi, length, beam, _known_lengths.get(mmsi), _known_beams.get(mmsi), dim_decision.reason,
            )
            length, beam = None, None

    effective_len = length if (length is not None and length > 0) else _known_lengths.get(mmsi)
    effective_beam = beam if (beam is not None and beam > 0) else _known_beams.get(mmsi)
    draft = sanitize_ais_draft(static.get("MaximumStaticDraught", None), length_m=effective_len)

    imo = read_imo(static.get("ImoNumber"))
    raw_callsign = static.get("CallSign") or (report_b.get("CallSign") if isinstance(report_b, dict) else "") or ""
    callsign = raw_callsign.strip() or None
    destination = (static.get("Destination") or "").strip() or None
    raw_name = static.get("Name") or (report_a.get("Name") if isinstance(report_a, dict) else "") or meta.get("ShipName") or ""
    name = raw_name.strip() or None

    now = datetime.now(timezone.utc)
    eta_data = static.get("Eta", {})
    eta = parse_ais_eta(eta_data, now) if eta_data else None

    flag = meta.get("country", None)
    if not flag and not is_synthetic_mmsi(mmsi):
        flag = flag_from_mmsi(mmsi)

    note_identity(mmsi, imo, name, now)

    retired_prev_mmsi: Optional[int] = None
    clear_clone_imo = False
    if is_valid_imo(imo) and not is_synthetic_mmsi(mmsi):
        prev_mmsi = _imo_to_active_mmsi.get(imo)
        if prev_mmsi is not None and prev_mmsi != mmsi:
            tp_prev = _last_real_ais_positions.get(prev_mmsi) or _last_trusted_positions.get(prev_mmsi)
            tp_curr = _last_real_ais_positions.get(mmsi) or _last_trusted_positions.get(mmsi)
            if tp_curr is None:
                pending = _pending_positions.get(mmsi)
                if pending is not None:
                    p_msg, p_key = pending
                    p_pos = p_msg.get("Message", {}).get(p_key, {})
                    p_lat, p_lon = p_pos.get("Latitude"), p_pos.get("Longitude")
                    if is_valid_coordinate(p_lat, p_lon):
                        tp_curr = {"lat": p_lat, "lon": p_lon}
            is_simultaneous_clone = False
            if (
                tp_prev
                and tp_prev.get("lat") is not None
                and tp_prev.get("lon") is not None
                and tp_prev.get("time") is not None
            ):
                prev_age_h = (now - _ensure_utc(tp_prev["time"])).total_seconds() / 3600.0
                if prev_age_h < 6.0:
                    if (
                        tp_curr
                        and tp_curr.get("lat") is not None
                        and tp_curr.get("lon") is not None
                    ):
                        sep_km = haversine_km(tp_prev["lat"], tp_prev["lon"], tp_curr["lat"], tp_curr["lon"])
                        if sep_km > 500.0:
                            is_simultaneous_clone = True
                            logger.warning(
                                "Simultaneous cross-ocean IMO %s collision: keeping active MMSI %s and ignoring cloned IMO on MMSI %s (%.1f km apart)",
                                imo,
                                prev_mmsi,
                                mmsi,
                                sep_km,
                            )
                    else:
                        # prev_mmsi is actively reporting (<6h) and mmsi has no known position yet:
                        # defer IMO takeover until a position confirms local proximity.
                        is_simultaneous_clone = True
                        # Expected defensive filtering (static packets repeat every few minutes),
                        # not an anomaly: log at INFO, once per (imo, mmsi) pair per cooldown.
                        if _should_log_imo_collision(imo, mmsi, now.timestamp()):
                            logger.info(
                                "Active IMO %s collision with unpositioned MMSI %s: keeping active MMSI %s (last seen %.1fh ago) until position confirms proximity",
                                imo,
                                mmsi,
                                prev_mmsi,
                                prev_age_h,
                            )
            if is_simultaneous_clone:
                imo = None
                clear_clone_imo = True
            else:
                retired_prev_mmsi = prev_mmsi
                _unregister_mmsi_from_caches(prev_mmsi)
                _known_tankers.discard(prev_mmsi)
                _imo_to_active_mmsi[imo] = mmsi
        else:
            _imo_to_active_mmsi[imo] = mmsi

    async with _batch_lock:
        if retired_prev_mmsi is not None:
            _vessel_batch.pop(retired_prev_mmsi, None)
            _clear_imo_vessel_mmsis.discard(retired_prev_mmsi)
            _retire_vessel_mmsis.add(retired_prev_mmsi)
        v_data = _vessel_batch.setdefault(mmsi, {"mmsi": mmsi})
        if clear_clone_imo:
            v_data.pop("imo", None)
            _clear_imo_vessel_mmsis.add(mmsi)
        elif imo:
            v_data["imo"] = imo
            _clear_imo_vessel_mmsis.discard(mmsi)
        if name:
            v_data["name"] = name
            _register_real_vessel_name(name, mmsi)
        if ship_type is not None: v_data["ship_type"] = ship_type
        if callsign: v_data["callsign"] = callsign
        if flag:
            v_data["flag"] = flag
            norm_flag = normalize_flag_code(flag)
            if norm_flag:
                _known_flags[mmsi] = norm_flag
        if length is not None:
            v_data["length"] = length
            if length > 0:
                _known_lengths[mmsi] = length
        if beam is not None:
            v_data["beam"] = beam
            if beam > 0:
                _known_beams[mmsi] = beam
        if mmsi not in _known_dwts and effective_len is not None:
            est_dwt = estimate_dwt_from_dimensions(effective_len, effective_beam)
            if est_dwt is not None:
                v_data["dwt"] = est_dwt
                _known_dwts[mmsi] = est_dwt
        if draft is not None:
            v_data["draft"] = draft
            _known_drafts[mmsi] = draft
        elif mmsi in _known_drafts and not is_draft_physically_valid(_known_drafts[mmsi], length_m=effective_len):
            del _known_drafts[mmsi]  # Accepted before the length was known. It must not go into new positions
        if destination: v_data["destination"] = destination
        if eta is not None:
            v_data["eta"] = eta
            v_data["eta_updated_at"] = now

    if newly_confirmed_tanker:
        pending = _pending_positions.pop(mmsi, None)
        if pending is not None:
            pending_msg, pending_key = pending
            await _handle_position_report(pending_msg, pending_key)

    # logger.debug(f"Static: MMSI={mmsi} name={name} type={ship_type}")

async def flush_batch():
    """Flush accumulated vessels and positions to DB."""
    global _vessel_batch, _position_batch, _short_vessel_dim_updates, _retire_vessel_mmsis, _clear_imo_vessel_mmsis

    async with _batch_lock:
        if (
            not _vessel_batch
            and not _position_batch
            and not _short_vessel_dim_updates
            and not _retire_vessel_mmsis
            and not _clear_imo_vessel_mmsis
        ):
            return

        current_vessels = _vessel_batch
        current_positions = _position_batch
        current_dim_updates = _short_vessel_dim_updates
        current_retire_mmsis = _retire_vessel_mmsis
        current_clear_imo_mmsis = _clear_imo_vessel_mmsis - current_retire_mmsis

        for retired_mmsi in current_retire_mmsis:
            current_vessels.pop(retired_mmsi, None)

        # Reset current accumulators
        _vessel_batch = {}
        _position_batch = []
        _short_vessel_dim_updates = {}
        _retire_vessel_mmsis = set()
        _clear_imo_vessel_mmsis = set()

    now = datetime.now(timezone.utc)

    try:
        flushed_vessels, flushed_positions = await flush_vessels_and_positions(
            async_session,
            current_vessels.values(),
            current_positions,
            dim_updates=current_dim_updates.values(),
            retire_mmsis=current_retire_mmsis,
            clear_imo_mmsis=current_clear_imo_mmsis,
            now=now,
        )
        logger.info(
            f"💾 Flushed {flushed_vessels} vessels and {flushed_positions} positions to DB"
        )
    except Exception as e:
        logger.error(f"Error flushing DB batch: {e}")

async def start_flush_task():
    """Periodic task to flush DB batches."""
    logger.info("Starting batch flush task, interval=2s")
    tick = 0
    while True:
        try:
            await asyncio.sleep(2)
            await flush_batch()
            tick += 1
            if tick % 30 == 0:
                await flush_identities(async_session, datetime.now(timezone.utc))
                ais_s = _source_stats["aisstream"]
                ow_s = _source_stats["openwaters"]
                hn_s = _source_stats["hormuz_now"]
                dt_s = _source_stats["digitraffic"]
                bw_s = _source_stats["barentswatch"]
                logger.info(
                    "📊 AIS sources: "
                    + (f"aisstream(msgs={ais_s['messages_received']}, tankers={ais_s['tanker_positions']}, glitches={ais_s['dropped_glitches']}) | " if settings.AISSTREAM_ENABLED else "")
                    + f"openwaters(msgs={ow_s['messages_received']}, tankers={ow_s['tanker_positions']}, glitches={ow_s['dropped_glitches']}, sub={ow_s['sub_sources']}) | "
                    f"hormuz_now(msgs={hn_s['messages_received']}, tankers={hn_s['tanker_positions']}, glitches={hn_s['dropped_glitches']}) | "
                    f"digitraffic(msgs={dt_s['messages_received']}, tankers={dt_s['tanker_positions']}, glitches={dt_s['dropped_glitches']}) | "
                    f"barentswatch(msgs={bw_s['messages_received']}, tankers={bw_s['tanker_positions']}, glitches={bw_s['dropped_glitches']})"
                )
        except asyncio.CancelledError:
            logger.info("Batch flush task cancelled")
            # Final flush before exit
            await flush_batch()
            await flush_identities(async_session, datetime.now(timezone.utc))
            break
        except Exception as e:
            logger.error(f"Flush task error: {e}")
