"""Continuous vessel uniqueness verification, duplicate/hijack cleanup, and self-healing worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models import (
    AISGap,
    CargoEvent,
    ChokepointTransit,
    STSEvent,
    SatelliteDetection,
    Vessel,
    VesselPosition,
    VesselSchedule,
    VesselScheduleHistory,
    VesselStateHistory,
    VoyageLeg,
)
from app.services.hormuz_now_ingestion import (
    SYNTHETIC_MMSI_BASE,
    are_lengths_compatible,
    is_self_sts_pair,
    is_synthetic_mmsi,
    normalize_vessel_name,
)
from app.services.position_cleanup import (
    _delete_rejected_times,
    _ensure_utc,
    _is_compressed_chunk_error,
)
from app.services.vessel_writer import run_with_deadlock_retry
from app.utils.cargo import contradicts_hull
from app.utils.geo import haversine_km, is_valid_coordinate
from app.utils.mmsi_mid import (
    flag_from_mmsi,
    is_in_hormuz_region,
    is_mmsi_flag_compatible,
    is_plausible_tanker_aspect_ratio,
    is_valid_imo,
    normalize_flag_code,
)
from app.utils.port_zones import commercial_tanker_filter
from app.utils.sts_spoofing import (
    classify_spoofing_sink_sts_clusters,
    find_spoofing_sink_sts_event_ids,
    verify_sts_event_tracks,
)

logger = logging.getLogger(__name__)


def _vessel_summary(v: Vessel) -> dict[str, Any]:
    """Serialize a Vessel row into a compact JSON-safe audit summary."""
    last_seen = getattr(v, "last_seen", None)
    return {
        "mmsi": v.mmsi,
        "name": getattr(v, "name", None),
        "imo": getattr(v, "imo", None),
        "flag": getattr(v, "flag", None),
        "length": getattr(v, "length", None),
        "beam": getattr(v, "beam", None),
        "dwt": getattr(v, "dwt", None),
        "last_lat": getattr(v, "last_lat", None),
        "last_lon": getattr(v, "last_lon", None),
        "last_seen": last_seen.isoformat() if isinstance(last_seen, datetime) else None,
        "last_source": getattr(v, "last_source", None),
    }


def _canonical_vessel_rank(v: Vessel, has_real_ais: bool) -> tuple:
    """Return a comparison tuple where higher ranks denote the canonical hull record."""
    is_real_mmsi = not is_synthetic_mmsi(v.mmsi)
    norm_flag = normalize_flag_code(getattr(v, "flag", None))
    mid_matches_stored_flag = bool(
        is_real_mmsi and norm_flag is not None and is_mmsi_flag_compatible(v.mmsi, norm_flag)
    )
    last_seen = getattr(v, "last_seen", None)
    last_seen_ts = _ensure_utc(last_seen).timestamp() if isinstance(last_seen, datetime) else 0.0
    return (
        1 if (is_real_mmsi and has_real_ais) else 0,
        1 if is_real_mmsi else 0,
        1 if mid_matches_stored_flag else 0,
        1 if is_valid_imo(getattr(v, "imo", None)) else 0,
        last_seen_ts,
        v.mmsi,
    )


async def _fetch_hormuz_real_ais_provenance(
    db: AsyncSession,
    mmsis: list[int],
) -> dict[int, dict[str, Any]]:
    """Query non-hormuz_now position history strictly for suspect hijacked MMSIs."""
    unique_mmsis = sorted(set(mmsis))
    if not unique_mmsis:
        return {}

    rows = (
        await db.execute(
            select(
                VesselPosition.mmsi,
                VesselPosition.latitude,
                VesselPosition.longitude,
                VesselPosition.time,
                VesselPosition.speed,
                VesselPosition.course,
                VesselPosition.source,
            )
            .where(
                VesselPosition.mmsi.in_(unique_mmsis),
                or_(VesselPosition.source.is_(None), VesselPosition.source != "hormuz_now"),
            )
            .order_by(VesselPosition.mmsi.asc(), VesselPosition.time.desc())
        )
    ).all()

    provenance: dict[int, dict[str, Any]] = {}
    for row in rows:
        lat = getattr(row, "latitude", None)
        lon = getattr(row, "longitude", None)
        ts = getattr(row, "time", None)
        if not is_valid_coordinate(lat, lon):
            continue
        entry = provenance.setdefault(
            row.mmsi,
            {"has_real_in_hormuz": False, "latest_real_pos": None},
        )
        if is_in_hormuz_region(lat, lon):
            entry["has_real_in_hormuz"] = True
        latest = entry["latest_real_pos"]
        if latest is None:
            entry["latest_real_pos"] = row
        elif isinstance(ts, datetime) and isinstance(getattr(latest, "time", None), datetime):
            if _ensure_utc(ts) > _ensure_utc(latest.time):
                entry["latest_real_pos"] = row

    return provenance


async def _delete_hormuz_positions_for_mmsi(
    db: AsyncSession,
    mmsi: int,
) -> tuple[int, int]:
    """Delete hormuz_now positions for a hijacked MMSI, handling compressed chunks safely."""
    times = list(
        (
            await db.execute(
                select(VesselPosition.time).where(
                    VesselPosition.mmsi == mmsi,
                    VesselPosition.source == "hormuz_now",
                )
            )
        )
        .scalars()
        .all()
    )
    if not times:
        return 0, 0
    return await _delete_rejected_times(db, mmsi, times)


def _has_real_ais_source(v: Vessel, provenance: dict[int, dict[str, Any]]) -> bool:
    if is_synthetic_mmsi(v.mmsi):
        return False
    src = getattr(v, "last_source", None)
    if src is not None and src != "hormuz_now":
        return True
    prov = provenance.get(v.mmsi)
    if prov and (prov.get("has_real_in_hormuz") or prov.get("latest_real_pos") is not None):
        return True
    return False


def _is_hijacked_real_vessel(v: Vessel, provenance: dict[int, dict[str, Any]]) -> bool:
    """Return True when a real ITU MMSI appears hijacked in Hormuz by hormuz_now."""
    if is_synthetic_mmsi(v.mmsi):
        return False
    if getattr(v, "last_source", None) != "hormuz_now":
        return False
    if is_mmsi_flag_compatible(v.mmsi, getattr(v, "flag", None)):
        return False
    prov = provenance.get(v.mmsi, {})
    if not prov.get("has_real_in_hormuz"):
        return True
    return not is_plausible_tanker_aspect_ratio(getattr(v, "length", None), getattr(v, "beam", None))


def _compatible_dwt(dwt_a: Optional[float], dwt_b: Optional[float]) -> bool:
    if dwt_a is None or dwt_b is None or dwt_a <= 0 or dwt_b <= 0:
        return False
    return abs(dwt_a - dwt_b) <= max(500.0, 0.15 * max(dwt_a, dwt_b))


def _pair_distance_and_max_km(
    a: Vessel,
    b: Vessel,
    *,
    max_cap_km: float = 1500.0,
) -> tuple[float, float]:
    lat_a, lon_a = getattr(a, "last_lat", None), getattr(a, "last_lon", None)
    lat_b, lon_b = getattr(b, "last_lat", None), getattr(b, "last_lon", None)
    if not (is_valid_coordinate(lat_a, lon_a) and is_valid_coordinate(lat_b, lon_b)):
        return 0.0, float("inf")
    dist_km = haversine_km(lat_a, lon_a, lat_b, lon_b)
    seen_a, seen_b = getattr(a, "last_seen", None), getattr(b, "last_seen", None)
    dt_hours = (
        abs((_ensure_utc(seen_a) - _ensure_utc(seen_b)).total_seconds()) / 3600.0
        if isinstance(seen_a, datetime) and isinstance(seen_b, datetime)
        else 0.0
    )
    max_km = max(150.0, min(dt_hours * 30.0, max_cap_km))
    return dist_km, max_km


# Two hulls whose reported lengths differ by more than this share are different ships, even
# with the same name side by side (e.g. two "PACIFIC SPIRIT"s, 99 m and 183 m, off Singapore).
SAME_HULL_MAX_LENGTH_DIFF = 0.25


def _clearly_different_hulls(a: Vessel, b: Vessel) -> bool:
    len_a, len_b = getattr(a, "length", None), getattr(b, "length", None)
    if not len_a or not len_b or len_a <= 0 or len_b <= 0:
        return False
    return abs(len_a - len_b) > SAME_HULL_MAX_LENGTH_DIFF * max(len_a, len_b)


def _is_same_name_proximity_pair(a: Vessel, b: Vessel, dist_km: float) -> bool:
    if dist_km > 5.0:
        return False
    norm_a = normalize_vessel_name(getattr(a, "name", None))
    norm_b = normalize_vessel_name(getattr(b, "name", None))
    if not (norm_a and norm_b and norm_a == norm_b):
        return False
    at_least_one_syn_or_hn = (
        is_synthetic_mmsi(a.mmsi)
        or is_synthetic_mmsi(b.mmsi)
        or getattr(a, "last_source", None) == "hormuz_now"
        or getattr(b, "last_source", None) == "hormuz_now"
    )
    if at_least_one_syn_or_hn:
        return True
    imo_a, imo_b = getattr(a, "imo", None), getattr(b, "imo", None)
    two_distinct_valid_imos = is_valid_imo(imo_a) and is_valid_imo(imo_b) and imo_a != imo_b
    return not two_distinct_valid_imos and not _clearly_different_hulls(a, b)


def _match_synthetic_to_real(
    syn: Vessel,
    real_vessels: list[Vessel],
) -> tuple[Optional[Vessel], float]:
    """Return `(best_real, dist_km)` if synthetic 990M+ vessel duplicates a real vessel."""
    syn_valid = is_valid_coordinate(getattr(syn, "last_lat", None), getattr(syn, "last_lon", None))
    syn_norm = normalize_vessel_name(getattr(syn, "name", None))
    best_real: Optional[Vessel] = None
    best_dist_km = float("inf")

    for real in real_vessels:
        same_valid_imo = (
            is_valid_imo(getattr(syn, "imo", None))
            and is_valid_imo(getattr(real, "imo", None))
            and syn.imo == real.imo
        )
        real_norm = normalize_vessel_name(getattr(real, "name", None))
        same_name = bool(syn_norm and real_norm and syn_norm == real_norm)
        if not (same_valid_imo or same_name):
            continue

        real_valid = is_valid_coordinate(getattr(real, "last_lat", None), getattr(real, "last_lon", None))
        dist_km = 0.0
        if syn_valid and real_valid:
            dist_km, max_km = _pair_distance_and_max_km(syn, real, max_cap_km=1500.0)
            if not same_valid_imo and dist_km > max_km:
                continue

        if not same_valid_imo:
            mid_compat = is_mmsi_flag_compatible(real.mmsi, getattr(syn, "flag", None))
            len_compat = are_lengths_compatible(
                getattr(syn, "length", None),
                getattr(real, "length", None),
                min_tol_m=15.0,
                rel_tol=0.15,
            )
            dwt_compat = _compatible_dwt(getattr(syn, "dwt", None), getattr(real, "dwt", None))
            close_enough = syn_valid and real_valid and dist_km <= 2.0
            cond_a = len_compat and (mid_compat or close_enough)
            cond_b = close_enough and (mid_compat or dwt_compat)
            if not (cond_a or cond_b):
                continue

        if best_real is None or dist_km < best_dist_km:
            best_real = real
            best_dist_km = dist_km

    return best_real, best_dist_km


async def _load_positioned_commercial_vessels(
    db: AsyncSession,
    *,
    active_within_hours: int,
    now: datetime,
) -> list[Vessel]:
    stmt = select(Vessel).where(
        Vessel.last_lat.isnot(None),
        Vessel.last_lon.isnot(None),
        commercial_tanker_filter(Vessel),
    )
    if active_within_hours > 0:
        stmt = stmt.where(Vessel.last_seen >= now - timedelta(hours=active_within_hours))
    stmt = stmt.order_by(Vessel.mmsi.asc())
    vessels = list((await db.execute(stmt)).scalars().all())
    return [
        v for v in vessels if is_valid_coordinate(getattr(v, "last_lat", None), getattr(v, "last_lon", None))
    ]


async def verify_vessel_uniqueness(
    db: AsyncSession,
    *,
    active_within_hours: int = 24,
) -> dict[str, Any]:
    """Audit active vessels and STS events for all 7 duplicate, hijack, and spoofing-sink integrity invariants."""
    now = datetime.now(timezone.utc)
    active_vessels = await _load_positioned_commercial_vessels(
        db, active_within_hours=active_within_hours, now=now
    )

    suspect_mmsis = [
        v.mmsi
        for v in active_vessels
        if not is_synthetic_mmsi(v.mmsi)
        and getattr(v, "last_source", None) == "hormuz_now"
        and not is_mmsi_flag_compatible(v.mmsi, getattr(v, "flag", None))
    ]
    provenance = await _fetch_hormuz_real_ais_provenance(db, suspect_mmsis)

    # 1. Duplicate valid IMOs
    by_imo: dict[int, list[Vessel]] = {}
    for v in active_vessels:
        if is_valid_imo(getattr(v, "imo", None)):
            by_imo.setdefault(int(v.imo), []).append(v)

    duplicate_imos: list[dict[str, Any]] = []
    covered_pairs: set[frozenset[int]] = set()
    for imo, group in sorted(by_imo.items()):
        if len(group) < 2:
            continue
        ranked = sorted(
            group,
            key=lambda v: _canonical_vessel_rank(v, _has_real_ais_source(v, provenance)),
            reverse=True,
        )
        duplicate_imos.append(
            {
                "imo": imo,
                "canonical_mmsi": ranked[0].mmsi,
                "duplicate_mmsis": [item.mmsi for item in ranked[1:]],
                "vessels": [_vessel_summary(item) for item in ranked],
            }
        )
        for i in range(len(ranked)):
            for j in range(i + 1, len(ranked)):
                covered_pairs.add(frozenset((ranked[i].mmsi, ranked[j].mmsi)))

    # 2. Zombie hormuz_now-hijacked real MMSIs
    hijacked_mmsis: set[int] = set()
    mmsi_flag_hijacks: list[dict[str, Any]] = []
    for v in active_vessels:
        if _is_hijacked_real_vessel(v, provenance):
            hijacked_mmsis.add(v.mmsi)
            prov = provenance.get(v.mmsi, {})
            mmsi_flag_hijacks.append(
                {
                    "mmsi": v.mmsi,
                    "name": getattr(v, "name", None),
                    "expected_flag": flag_from_mmsi(v.mmsi),
                    "stored_flag": normalize_flag_code(getattr(v, "flag", None)),
                    "aspect_ratio_plausible": is_plausible_tanker_aspect_ratio(
                        getattr(v, "length", None), getattr(v, "beam", None)
                    ),
                    "has_real_ais_outside_hormuz": prov.get("latest_real_pos") is not None,
                    "vessel": _vessel_summary(v),
                }
            )

    # 3. Synthetic 990M+ duplicating a non-hijacked real vessel
    syn_vessels = [v for v in active_vessels if is_synthetic_mmsi(v.mmsi)]
    real_non_hijacked = [
        v for v in active_vessels if not is_synthetic_mmsi(v.mmsi) and v.mmsi not in hijacked_mmsis
    ]
    synthetic_real_duplicates: list[dict[str, Any]] = []
    for syn in syn_vessels:
        best_real, dist_km = _match_synthetic_to_real(syn, real_non_hijacked)
        if best_real is None:
            continue
        covered_pairs.add(frozenset((syn.mmsi, best_real.mmsi)))
        synthetic_real_duplicates.append(
            {
                "synthetic_mmsi": syn.mmsi,
                "real_mmsi": best_real.mmsi,
                "name": getattr(syn, "name", None),
                "distance_km": round(dist_km, 3),
                "synthetic": _vessel_summary(syn),
                "real": _vessel_summary(best_real),
            }
        )

    # 4. Synthetic-to-synthetic duplicates with same canonical name & compatible flag/length
    syn_by_name: dict[str, list[Vessel]] = {}
    for syn in syn_vessels:
        norm = normalize_vessel_name(getattr(syn, "name", None))
        if norm:
            syn_by_name.setdefault(norm, []).append(syn)

    synthetic_synthetic_duplicates: list[dict[str, Any]] = []
    for _, group in sorted(syn_by_name.items()):
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                fa = normalize_flag_code(getattr(a, "flag", None))
                fb = normalize_flag_code(getattr(b, "flag", None))
                if fa and fb and fa != fb:
                    continue
                if not are_lengths_compatible(getattr(a, "length", None), getattr(b, "length", None)):
                    continue
                dist_km, max_km = _pair_distance_and_max_km(a, b, max_cap_km=1500.0)
                if dist_km > max_km:
                    continue
                covered_pairs.add(frozenset((a.mmsi, b.mmsi)))
                ranked = sorted(
                    (a, b),
                    key=lambda v: _canonical_vessel_rank(v, False),
                    reverse=True,
                )
                synthetic_synthetic_duplicates.append(
                    {
                        "name": a.name,
                        "canonical_mmsi": ranked[0].mmsi,
                        "duplicate_mmsi": ranked[1].mmsi,
                        "distance_km": round(dist_km, 3),
                        "vessels": [_vessel_summary(ranked[0]), _vessel_summary(ranked[1])],
                    }
                )

    # 5. Same canonical name within <= 5 km (not already reported above or involving a hijack)
    by_name: dict[str, list[Vessel]] = {}
    for v in active_vessels:
        if v.mmsi in hijacked_mmsis:
            continue
        norm = normalize_vessel_name(getattr(v, "name", None))
        if norm:
            by_name.setdefault(norm, []).append(v)

    same_name_proximity_duplicates: list[dict[str, Any]] = []
    for _, group in sorted(by_name.items()):
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                pair = frozenset((a.mmsi, b.mmsi))
                if pair in covered_pairs:
                    continue
                dist_km = haversine_km(a.last_lat, a.last_lon, b.last_lat, b.last_lon)
                if not _is_same_name_proximity_pair(a, b, dist_km):
                    continue
                ranked = sorted(
                    (a, b),
                    key=lambda v: _canonical_vessel_rank(v, _has_real_ais_source(v, provenance)),
                    reverse=True,
                )
                same_name_proximity_duplicates.append(
                    {
                        "name": ranked[0].name,
                        "canonical_mmsi": ranked[0].mmsi,
                        "duplicate_mmsi": ranked[1].mmsi,
                        "distance_km": round(dist_km, 3),
                        "vessels": [_vessel_summary(ranked[0]), _vessel_summary(ranked[1])],
                    }
                )

    # 6. Phantom self-STS or Hormuz hijack STS events
    all_sts = list((await db.execute(select(STSEvent))).scalars().all())
    vessel_map: dict[int, Vessel] = {v.mmsi: v for v in active_vessels}
    missing_mmsis = sorted(
        {
            m
            for evt in all_sts
            for m in (evt.vessel_a_mmsi, evt.vessel_b_mmsi)
            if m and m not in vessel_map
        }
    )
    if missing_mmsis:
        extra_vessels = (await db.execute(select(Vessel).where(Vessel.mmsi.in_(missing_mmsis)))).scalars().all()
        for v in extra_vessels:
            vessel_map[v.mmsi] = v

    self_sts_events: list[dict[str, Any]] = []
    self_sts_id_set: set[Any] = set()
    for evt in all_sts:
        va = vessel_map.get(evt.vessel_a_mmsi)
        vb = vessel_map.get(evt.vessel_b_mmsi)
        involves_hijack = (
            evt.vessel_a_mmsi in hijacked_mmsis or evt.vessel_b_mmsi in hijacked_mmsis
        ) and is_in_hormuz_region(getattr(evt, "lat", None), getattr(evt, "lon", None))
        is_self = is_self_sts_pair(
            evt.vessel_a_mmsi,
            evt.vessel_b_mmsi,
            imo_a=getattr(va, "imo", None),
            imo_b=getattr(vb, "imo", None),
            name_a=getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
            name_b=getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
            length_a=getattr(va, "length", None),
            length_b=getattr(vb, "length", None),
            dwt_a=getattr(va, "dwt", None),
            dwt_b=getattr(vb, "dwt", None),
            flag_a=getattr(va, "flag", None),
            flag_b=getattr(vb, "flag", None),
        )
        if is_self or involves_hijack:
            self_sts_id_set.add(evt.id)
            self_sts_events.append(
                {
                    "id": str(evt.id),
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                    "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                    "lat": getattr(evt, "lat", None),
                    "lon": getattr(evt, "lon", None),
                    "status": getattr(evt, "status", None),
                }
            )

    # 7. GNSS spoofing-sink STS bursts (>=3 concurrent or >=4 tight-window distinct physical hulls)
    remaining_sts = [evt for evt in all_sts if evt.id not in self_sts_id_set]
    spoofing_clusters = classify_spoofing_sink_sts_clusters(
        remaining_sts,
        vessels_by_mmsi=vessel_map,
    )
    spoofing_sink_sts_events: list[dict[str, Any]] = [
        {
            "center_lat": round(cluster.center_lat, 5),
            "center_lon": round(cluster.center_lon, 5),
            "event_count": len(cluster.event_ids),
            "distinct_vessel_count": cluster.distinct_hull_count,
            "is_concurrent_crowd": cluster.is_concurrent_crowd,
            "sample_event_ids": [str(eid) for eid in cluster.event_ids[:10]],
        }
        for cluster in spoofing_clusters
    ]

    # 8. STS events still referencing retired/bad MMSIs (unpositioned synthetic 990M+ or duplicate-IMO losers)
    spoofing_id_set = {eid for cluster in spoofing_clusters for eid in cluster.event_ids}
    active_imo_set = {
        int(v.imo) for v in active_vessels if is_valid_imo(getattr(v, "imo", None))
    }
    bad_mmsi_sts_events: list[dict[str, Any]] = []
    for evt in remaining_sts:
        if evt.id in spoofing_id_set:
            continue
        va = vessel_map.get(evt.vessel_a_mmsi)
        vb = vessel_map.get(evt.vessel_b_mmsi)
        bad_mmsis = []
        if va is not None and _is_retired_bad_vessel(va, active_imo_set):
            bad_mmsis.append(evt.vessel_a_mmsi)
        if vb is not None and _is_retired_bad_vessel(vb, active_imo_set):
            bad_mmsis.append(evt.vessel_b_mmsi)
        if bad_mmsis:
            bad_mmsi_sts_events.append(
                {
                    "id": str(evt.id),
                    "bad_mmsis": bad_mmsis,
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                    "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                    "status": getattr(evt, "status", None),
                }
            )

    counts = {
        "duplicate_imos": len(duplicate_imos),
        "mmsi_flag_hijacks": len(mmsi_flag_hijacks),
        "synthetic_real_duplicates": len(synthetic_real_duplicates),
        "synthetic_synthetic_duplicates": len(synthetic_synthetic_duplicates),
        "same_name_proximity_duplicates": len(same_name_proximity_duplicates),
        "self_sts_events": len(self_sts_events),
        "spoofing_sink_sts_events": sum(c["event_count"] for c in spoofing_sink_sts_events),
        "bad_mmsi_sts_events": len(bad_mmsi_sts_events),
    }
    total_violations = sum(counts.values())
    status = "PASS" if total_violations == 0 else "FAIL"

    return {
        "status": status,
        "checked_at": now.isoformat(),
        "active_within_hours": active_within_hours,
        "active_vessels_checked": len(active_vessels),
        "total_violations": total_violations,
        "counts": counts,
        "duplicate_imos": duplicate_imos,
        "mmsi_flag_hijacks": mmsi_flag_hijacks,
        "synthetic_real_duplicates": synthetic_real_duplicates,
        "synthetic_synthetic_duplicates": synthetic_synthetic_duplicates,
        "same_name_proximity_duplicates": same_name_proximity_duplicates,
        "self_sts_events": self_sts_events,
        "spoofing_sink_sts_events": spoofing_sink_sts_events,
        "bad_mmsi_sts_events": bad_mmsi_sts_events,
    }


def _backfill_winner_metadata(winner: Vessel, loser: Vessel) -> None:
    """Copy non-conflicting missing metadata from a retired duplicate onto the canonical hull."""
    is_real_winner = not is_synthetic_mmsi(winner.mmsi)
    loser_flag = getattr(loser, "flag", None)
    flag_ok = (not is_real_winner) or is_mmsi_flag_compatible(winner.mmsi, loser_flag)
    if not getattr(winner, "flag", None) and loser_flag and flag_ok:
        winner.flag = loser_flag
    fits = not contradicts_hull(getattr(loser, "dwt", None), getattr(winner, "length", None), getattr(winner, "beam", None))
    if not getattr(winner, "dwt", None) and getattr(loser, "dwt", None) and flag_ok and fits:
        winner.dwt = loser.dwt
        winner.dwt_source = getattr(loser, "dwt_source", None)
    if not getattr(winner, "tanker_type", None) and getattr(loser, "tanker_type", None):
        winner.tanker_type = loser.tanker_type
        winner.tanker_type_source = getattr(loser, "tanker_type_source", None)
    if not getattr(winner, "length", None) and getattr(loser, "length", None):
        winner.length = loser.length


def _is_retired_bad_vessel(vessel: Vessel, active_imo_set: set[int]) -> bool:
    """Return True if *vessel* is an unpositioned retired synthetic or duplicate-IMO MMSI."""
    if getattr(vessel, "last_lat", None) is not None or getattr(vessel, "last_lon", None) is not None:
        return False
    if is_synthetic_mmsi(vessel.mmsi):
        return True
    imo = getattr(vessel, "imo", None)
    if is_valid_imo(imo) and int(imo) in active_imo_set:
        return True
    return False


async def _purge_bad_mmsi_downstream_data(
    db: AsyncSession,
    bad_mmsis: list[int],
    *,
    now: datetime,
) -> dict[str, int]:
    """Delete wrong downstream rows across all vessel-linked tables for retired/bad MMSIs.

    Never deletes rows from ``vessels`` itself (which may be FK-referenced by compressed
    TimescaleDB chunks on ``vessel_positions``), and uses nested savepoints for TimescaleDB
    hypertables so compressed chunks never abort the cleanup transaction.
    """
    counts = {
        "ais_gaps_deleted": 0,
        "chokepoint_transits_deleted": 0,
        "schedules_deleted": 0,
        "schedule_history_deleted": 0,
        "state_history_deleted": 0,
        "cargo_events_deleted": 0,
        "voyage_legs_deleted": 0,
        "satellite_detections_unlinked": 0,
        "synthetic_positions_deleted": 0,
    }
    if not bad_mmsis:
        return counts

    chunk_size = 1000
    for start in range(0, len(bad_mmsis), chunk_size):
        chunk = bad_mmsis[start : start + chunk_size]

        res = await db.execute(delete(AISGap).where(AISGap.mmsi.in_(chunk)))
        counts["ais_gaps_deleted"] += int(getattr(res, "rowcount", 0) or 0)

        uncompressed_cutoff = now - timedelta(days=3)
        try:
            async with db.begin_nested():
                res = await db.execute(
                    delete(ChokepointTransit).where(ChokepointTransit.mmsi.in_(chunk))
                )
                counts["chokepoint_transits_deleted"] += int(getattr(res, "rowcount", 0) or 0)
        except DBAPIError as exc:
            if not _is_compressed_chunk_error(exc):
                raise
            # Bulk delete hit an older compressed chunk; delete recent uncompressed transits
            # and resolve any remaining open transits.
            try:
                async with db.begin_nested():
                    res = await db.execute(
                        delete(ChokepointTransit).where(
                            ChokepointTransit.mmsi.in_(chunk),
                            ChokepointTransit.entry_time >= uncompressed_cutoff,
                        )
                    )
                    counts["chokepoint_transits_deleted"] += int(getattr(res, "rowcount", 0) or 0)
            except DBAPIError as exc2:
                if not _is_compressed_chunk_error(exc2):
                    raise
            try:
                async with db.begin_nested():
                    await db.execute(
                        update(ChokepointTransit)
                        .where(
                            ChokepointTransit.mmsi.in_(chunk),
                            ChokepointTransit.exit_time.is_(None),
                        )
                        .values(exit_time=now)
                    )
            except DBAPIError as exc3:
                if not _is_compressed_chunk_error(exc3):
                    raise

        for model, key in (
            (VesselSchedule, "schedules_deleted"),
            (VesselScheduleHistory, "schedule_history_deleted"),
            (VesselStateHistory, "state_history_deleted"),
            (CargoEvent, "cargo_events_deleted"),
            (VoyageLeg, "voyage_legs_deleted"),
        ):
            res = await db.execute(delete(model).where(model.mmsi.in_(chunk)))
            counts[key] += int(getattr(res, "rowcount", 0) or 0)

        res = await db.execute(
            update(SatelliteDetection)
            .where(SatelliteDetection.matched_mmsi.in_(chunk))
            .values(matched_mmsi=None)
        )
        counts["satellite_detections_unlinked"] += int(getattr(res, "rowcount", 0) or 0)

        syn_chunk = [m for m in chunk if is_synthetic_mmsi(m)]
        if syn_chunk:
            try:
                async with db.begin_nested():
                    res = await db.execute(
                        delete(VesselPosition)
                        .where(VesselPosition.mmsi.in_(syn_chunk))
                        .execution_options(synchronize_session=False)
                    )
                    counts["synthetic_positions_deleted"] += int(getattr(res, "rowcount", 0) or 0)
            except DBAPIError as exc:
                if not _is_compressed_chunk_error(exc):
                    raise
                # Older retired synthetic MMSIs may have >3d compressed chunks; still purge
                # recent uncompressed rows (<3d) so newly retired synthetic ghosts are cleaned.
                try:
                    async with db.begin_nested():
                        res = await db.execute(
                            delete(VesselPosition)
                            .where(
                                VesselPosition.mmsi.in_(syn_chunk),
                                VesselPosition.time >= uncompressed_cutoff,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        counts["synthetic_positions_deleted"] += int(getattr(res, "rowcount", 0) or 0)
                except DBAPIError as exc2:
                    if not _is_compressed_chunk_error(exc2):
                        raise

    return counts


async def cleanup_duplicate_vessels(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    active_within_hours: int = 0,
) -> dict[str, Any]:
    """Repair hijacked real MMSIs, retire duplicate classes safely, and delete self-STS & spoofing-sink STS rows."""
    now = datetime.now(timezone.utc)
    positioned = await _load_positioned_commercial_vessels(
        db, active_within_hours=active_within_hours, now=now
    )
    all_real_named = list(
        (
            await db.execute(
                select(Vessel).where(
                    Vessel.mmsi < SYNTHETIC_MMSI_BASE,
                    or_(Vessel.name.isnot(None), Vessel.imo.isnot(None)),
                )
            )
        )
        .scalars()
        .all()
    )

    vessel_by_mmsi: dict[int, Vessel] = {v.mmsi: v for v in all_real_named}
    for v in positioned:
        vessel_by_mmsi[v.mmsi] = v

    suspect_mmsis = [
        v.mmsi
        for v in positioned
        if not is_synthetic_mmsi(v.mmsi)
        and getattr(v, "last_source", None) == "hormuz_now"
        and not is_mmsi_flag_compatible(v.mmsi, getattr(v, "flag", None))
    ]
    provenance = await _fetch_hormuz_real_ais_provenance(db, suspect_mmsis)

    retired_set: set[int] = set()
    hijacked_mmsis: set[int] = set()
    hormuz_positions_deleted = 0
    hormuz_positions_skipped_compressed = 0

    # Pass 1: Repair / retire hormuz_now-hijacked real MMSIs
    repaired_hijacked_vessels: list[dict[str, Any]] = []
    for v in positioned:
        if not _is_hijacked_real_vessel(v, provenance):
            continue
        hijacked_mmsis.add(v.mmsi)
        prev_flag = normalize_flag_code(getattr(v, "flag", None))
        prov = provenance.get(v.mmsi, {})
        latest_real = prov.get("latest_real_pos")

        if not dry_run:
            deleted, skipped = await _delete_hormuz_positions_for_mmsi(db, v.mmsi)
            hormuz_positions_deleted += deleted
            hormuz_positions_skipped_compressed += skipped

        if latest_real is not None:
            action = "restored_to_real_ais"
            if not dry_run:
                v.last_lat = latest_real.latitude
                v.last_lon = latest_real.longitude
                v.last_seen = latest_real.time
                v.last_speed = getattr(latest_real, "speed", None)
                v.last_course = getattr(latest_real, "course", None)
                v.last_source = getattr(latest_real, "source", None)
                v.flag = flag_from_mmsi(v.mmsi)
                v.dwt = None
                v.dwt_source = None
                v.tanker_type = v.tanker_type_source = None
                if not is_plausible_tanker_aspect_ratio(getattr(v, "length", None), getattr(v, "beam", None)):
                    v.length = None
        else:
            action = "retired_phantom_hijack"
            retired_set.add(v.mmsi)
            if not dry_run:
                v.last_lat = None
                v.last_lon = None
                v.operational_state = None
                v.last_source = None
                v.flag = flag_from_mmsi(v.mmsi)
                v.dwt = None
                v.dwt_source = None
                v.tanker_type = v.tanker_type_source = None
                if not is_plausible_tanker_aspect_ratio(getattr(v, "length", None), getattr(v, "beam", None)):
                    v.length = None

        repaired_hijacked_vessels.append(
            {
                "mmsi": v.mmsi,
                "name": getattr(v, "name", None),
                "action": action,
                "expected_flag": flag_from_mmsi(v.mmsi),
                "stored_flag": prev_flag,
            }
        )

    # Pass 2: Retire duplicate valid-IMO losers among remaining active positioned vessels
    retired_duplicate_imo_vessels: list[dict[str, Any]] = []
    by_imo: dict[int, list[Vessel]] = {}
    for v in positioned:
        if v.mmsi in retired_set:
            continue
        if is_valid_imo(getattr(v, "imo", None)):
            by_imo.setdefault(int(v.imo), []).append(v)

    active_imo_winners: dict[int, Vessel] = {}
    for imo, group in sorted(by_imo.items()):
        ranked = sorted(
            group,
            key=lambda v: _canonical_vessel_rank(v, _has_real_ais_source(v, provenance)),
            reverse=True,
        )
        winner = ranked[0]
        active_imo_winners[imo] = winner
        if len(group) < 2:
            continue
        for loser in ranked[1:]:
            retired_set.add(loser.mmsi)
            retired_duplicate_imo_vessels.append(
                {
                    "imo": imo,
                    "retired_mmsi": loser.mmsi,
                    "retired_name": getattr(loser, "name", None),
                    "canonical_mmsi": winner.mmsi,
                    "canonical_name": getattr(winner, "name", None),
                }
            )
            if not dry_run:
                _backfill_winner_metadata(winner, loser)
                loser.imo = None
                loser.last_lat = None
                loser.last_lon = None
                loser.operational_state = None

    # Pass 2b: Scrub stale duplicate IMOs from already-retired/unpositioned rows
    # so subsequent position reports on those MMSIs cannot resurrect duplicate_imos
    cleared_stale_imo_vessels: list[dict[str, Any]] = []
    for v in all_real_named:
        if v.mmsi in retired_set:
            continue
        v_imo = getattr(v, "imo", None)
        if not is_valid_imo(v_imo):
            continue
        winner = active_imo_winners.get(int(v_imo))
        if winner is None or winner.mmsi == v.mmsi:
            continue
        cleared_stale_imo_vessels.append(
            {
                "imo": int(v_imo),
                "cleared_mmsi": v.mmsi,
                "cleared_name": getattr(v, "name", None),
                "canonical_mmsi": winner.mmsi,
                "canonical_name": getattr(winner, "name", None),
            }
        )
        if not dry_run:
            v.imo = None

    # Pass 3: Retire synthetic 990M+ duplicates of real vessels (including DWT/proximity override).
    # Pass 1 either retired a hijacked vessel (already in retired_set) or restored it to its real
    # AIS fix; a restored vessel is a legitimate real anchor and must stay eligible here, exactly as
    # verify_vessel_uniqueness() (which no longer sees it as hijacked) treats it.
    retired_synthetic_vessels: list[dict[str, Any]] = []
    syn_active = [v for v in positioned if is_synthetic_mmsi(v.mmsi) and v.mmsi not in retired_set]
    real_candidates = [
        v
        for v in all_real_named
        if v.mmsi not in retired_set
    ]
    real_seen = {v.mmsi for v in real_candidates}
    for v in positioned:
        if not is_synthetic_mmsi(v.mmsi) and v.mmsi not in retired_set:
            if v.mmsi not in real_seen:
                real_candidates.append(v)
                real_seen.add(v.mmsi)

    for syn in syn_active:
        best_real, best_dist_km = _match_synthetic_to_real(syn, real_candidates)
        if best_real is None:
            continue
        retired_set.add(syn.mmsi)
        retired_synthetic_vessels.append(
            {
                "synthetic_mmsi": syn.mmsi,
                "synthetic_name": getattr(syn, "name", None),
                "real_mmsi": best_real.mmsi,
                "real_name": getattr(best_real, "name", None),
                "distance_km": round(best_dist_km, 3),
            }
        )
        if not dry_run:
            _backfill_winner_metadata(best_real, syn)
            syn.last_lat = None
            syn.last_lon = None
            syn.operational_state = None

    # Pass 4: Retire synthetic-to-synthetic duplicates (e.g. NEEMO rotated MarineTraffic IDs)
    retired_duplicate_synthetic_vessels: list[dict[str, Any]] = []
    syn_by_name: dict[str, list[Vessel]] = {}
    for syn in positioned:
        if not is_synthetic_mmsi(syn.mmsi) or syn.mmsi in retired_set:
            continue
        norm = normalize_vessel_name(getattr(syn, "name", None))
        if norm:
            syn_by_name.setdefault(norm, []).append(syn)

    for _, group in sorted(syn_by_name.items()):
        if len(group) < 2:
            continue
        ranked = sorted(group, key=lambda v: _canonical_vessel_rank(v, False), reverse=True)
        for idx, anchor in enumerate(ranked):
            if anchor.mmsi in retired_set:
                continue
            fa = normalize_flag_code(getattr(anchor, "flag", None))
            for cand in ranked[idx + 1 :]:
                if cand.mmsi in retired_set:
                    continue
                fb = normalize_flag_code(getattr(cand, "flag", None))
                if fa and fb and fa != fb:
                    continue
                if not are_lengths_compatible(getattr(anchor, "length", None), getattr(cand, "length", None)):
                    continue
                dist_km, max_km = _pair_distance_and_max_km(anchor, cand, max_cap_km=1500.0)
                if dist_km > max_km:
                    continue
                retired_set.add(cand.mmsi)
                retired_duplicate_synthetic_vessels.append(
                    {
                        "name": getattr(anchor, "name", None),
                        "retired_mmsi": cand.mmsi,
                        "canonical_mmsi": anchor.mmsi,
                        "distance_km": round(dist_km, 3),
                    }
                )
                if not dry_run:
                    _backfill_winner_metadata(anchor, cand)
                    cand.last_lat = None
                    cand.last_lon = None
                    cand.operational_state = None

    # Pass 5: Retire remaining <= 5 km same-name proximity duplicates
    retired_proximity_duplicates: list[dict[str, Any]] = []
    remaining_by_name: dict[str, list[Vessel]] = {}
    for v in positioned:
        if v.mmsi in retired_set:
            continue
        norm = normalize_vessel_name(getattr(v, "name", None))
        if norm:
            remaining_by_name.setdefault(norm, []).append(v)

    for _, group in sorted(remaining_by_name.items()):
        if len(group) < 2:
            continue
        ranked = sorted(
            group,
            key=lambda v: _canonical_vessel_rank(v, _has_real_ais_source(v, provenance)),
            reverse=True,
        )
        for idx, anchor in enumerate(ranked):
            if anchor.mmsi in retired_set:
                continue
            for cand in ranked[idx + 1 :]:
                if cand.mmsi in retired_set:
                    continue
                dist_km = haversine_km(anchor.last_lat, anchor.last_lon, cand.last_lat, cand.last_lon)
                if not _is_same_name_proximity_pair(anchor, cand, dist_km):
                    continue
                retired_set.add(cand.mmsi)
                retired_proximity_duplicates.append(
                    {
                        "name": getattr(anchor, "name", None),
                        "retired_mmsi": cand.mmsi,
                        "canonical_mmsi": anchor.mmsi,
                        "distance_km": round(dist_km, 3),
                    }
                )
                if not dry_run:
                    _backfill_winner_metadata(anchor, cand)
                    cand.last_lat = None
                    cand.last_lon = None
                    cand.operational_state = None

    # Pass 6 & 7: Load STS events, identify all newly + previously retired bad MMSIs,
    # purge all wrong downstream rows, and delete self-STS / bad-MMSI / spoofing-sink / teleport-ghost STS rows.
    retired_mmsis = sorted(retired_set)
    active_imo_set = {
        int(v.imo)
        for v in positioned
        if v.mmsi not in retired_set and is_valid_imo(getattr(v, "imo", None))
    }

    all_sts = list((await db.execute(select(STSEvent))).scalars().all())
    missing_mmsis = sorted(
        {
            m
            for evt in all_sts
            for m in (evt.vessel_a_mmsi, evt.vessel_b_mmsi)
            if m and m not in vessel_by_mmsi
        }
    )
    if missing_mmsis:
        extra_vessels = (await db.execute(select(Vessel).where(Vessel.mmsi.in_(missing_mmsis)))).scalars().all()
        for v in extra_vessels:
            vessel_by_mmsi[v.mmsi] = v

    all_bad_mmsis: set[int] = set(retired_set)
    for mmsi_val, v in vessel_by_mmsi.items():
        if _is_retired_bad_vessel(v, active_imo_set):
            all_bad_mmsis.add(mmsi_val)

    # Also include any already-retired unpositioned synthetic 990M+ vessels not referenced by STS
    # so their lingering AISGap / ChokepointTransit / schedule / uncompressed position rows are purged.
    if not dry_run:
        retired_syn_rows = (
            await db.execute(
                select(Vessel.mmsi).where(
                    Vessel.mmsi >= SYNTHETIC_MMSI_BASE,
                    Vessel.last_lat.is_(None),
                    Vessel.last_lon.is_(None),
                )
            )
        ).scalars().all()
        for m in retired_syn_rows:
            if isinstance(m, int):
                all_bad_mmsis.add(m)

    bad_mmsi_purge_counts = (
        await _purge_bad_mmsi_downstream_data(db, sorted(all_bad_mmsis), now=now)
        if (not dry_run and all_bad_mmsis)
        else {
            "ais_gaps_deleted": 0,
            "chokepoint_transits_deleted": 0,
            "schedules_deleted": 0,
            "schedule_history_deleted": 0,
            "state_history_deleted": 0,
            "cargo_events_deleted": 0,
            "voyage_legs_deleted": 0,
            "satellite_detections_unlinked": 0,
            "synthetic_positions_deleted": 0,
        }
    )

    deleted_self_sts_events: list[dict[str, Any]] = []
    deleted_bad_mmsi_sts_events: list[dict[str, Any]] = []
    deleted_sts_ids: list[Any] = []
    removed_sts_id_set: set[Any] = set()
    for evt in all_sts:
        va = vessel_by_mmsi.get(evt.vessel_a_mmsi)
        vb = vessel_by_mmsi.get(evt.vessel_b_mmsi)
        involves_hijack = (
            evt.vessel_a_mmsi in hijacked_mmsis or evt.vessel_b_mmsi in hijacked_mmsis
        ) and is_in_hormuz_region(getattr(evt, "lat", None), getattr(evt, "lon", None))
        is_self = is_self_sts_pair(
            evt.vessel_a_mmsi,
            evt.vessel_b_mmsi,
            imo_a=getattr(va, "imo", None),
            imo_b=getattr(vb, "imo", None),
            name_a=getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
            name_b=getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
            length_a=getattr(va, "length", None),
            length_b=getattr(vb, "length", None),
            dwt_a=getattr(va, "dwt", None),
            dwt_b=getattr(vb, "dwt", None),
            flag_a=getattr(va, "flag", None),
            flag_b=getattr(vb, "flag", None),
        )
        if is_self or involves_hijack:
            removed_sts_id_set.add(evt.id)
            deleted_sts_ids.append(evt.id)
            deleted_self_sts_events.append(
                {
                    "id": str(evt.id),
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                    "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                }
            )
            continue

        if evt.vessel_a_mmsi in all_bad_mmsis or evt.vessel_b_mmsi in all_bad_mmsis:
            removed_sts_id_set.add(evt.id)
            deleted_sts_ids.append(evt.id)
            deleted_bad_mmsi_sts_events.append(
                {
                    "id": str(evt.id),
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                    "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                }
            )

    remaining_sts = [evt for evt in all_sts if evt.id not in removed_sts_id_set]
    spoofing_sts_ids = find_spoofing_sink_sts_event_ids(
        remaining_sts,
        vessels_by_mmsi=vessel_by_mmsi,
    )
    deleted_spoofing_sts_events: list[dict[str, Any]] = []
    if spoofing_sts_ids:
        for evt in remaining_sts:
            if evt.id not in spoofing_sts_ids:
                continue
            removed_sts_id_set.add(evt.id)
            deleted_sts_ids.append(evt.id)
            va = vessel_by_mmsi.get(evt.vessel_a_mmsi)
            vb = vessel_by_mmsi.get(evt.vessel_b_mmsi)
            deleted_spoofing_sts_events.append(
                {
                    "id": str(evt.id),
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                    "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                    "lat": getattr(evt, "lat", None),
                    "lon": getattr(evt, "lon", None),
                }
            )

    # Verify remaining recent (30d) STS events against despiked VesselPosition tracks to purge
    # 2-ship GNSS teleport-ghost STS rows (e.g., anchored tankers briefly spoofed 50 km offshore).
    deleted_teleport_sts_events: list[dict[str, Any]] = []
    track_cutoff = now - timedelta(days=30)
    recent_remaining_sts = [
        evt
        for evt in all_sts
        if evt.id not in removed_sts_id_set
        and isinstance(getattr(evt, "start_time", None), datetime)
        and _ensure_utc(evt.start_time) >= track_cutoff
    ]
    if recent_remaining_sts:
        context_delta = timedelta(hours=settings.STS_TRACK_VERIFY_CONTEXT_HOURS)
        batch_size = 20
        for batch_start in range(0, len(recent_remaining_sts), batch_size):
            batch_evts = recent_remaining_sts[batch_start : batch_start + batch_size]
            evt_filters = []
            for evt in batch_evts:
                ev_start = _ensure_utc(evt.start_time)
                ev_end = _ensure_utc(getattr(evt, "end_time", None) or evt.start_time)
                evt_filters.append(
                    and_(
                        VesselPosition.mmsi.in_((evt.vessel_a_mmsi, evt.vessel_b_mmsi)),
                        VesselPosition.time >= ev_start - context_delta,
                        VesselPosition.time <= ev_end + context_delta,
                    )
                )
            pos_rows = (
                await db.execute(
                    select(
                        VesselPosition.mmsi,
                        VesselPosition.time,
                        VesselPosition.latitude,
                        VesselPosition.longitude,
                        VesselPosition.speed,
                    )
                    .where(or_(*evt_filters))
                    .order_by(VesselPosition.time.asc())
                )
            ).all()
            pos_by_mmsi: dict[int, list] = {}
            for row in pos_rows:
                if hasattr(row, "mmsi") and hasattr(row, "time") and hasattr(row, "latitude"):
                    pos_by_mmsi.setdefault(int(row.mmsi), []).append(row)

            if not pos_by_mmsi:
                continue
            for evt in batch_evts:
                is_valid, reason = verify_sts_event_tracks(
                    evt,
                    pos_by_mmsi.get(evt.vessel_a_mmsi, ()),
                    pos_by_mmsi.get(evt.vessel_b_mmsi, ()),
                    verify_radius_m=settings.STS_TRACK_VERIFY_RADIUS_M,
                    context_hours=settings.STS_TRACK_VERIFY_CONTEXT_HOURS,
                )
                if not is_valid:
                    removed_sts_id_set.add(evt.id)
                    deleted_sts_ids.append(evt.id)
                    va = vessel_by_mmsi.get(evt.vessel_a_mmsi)
                    vb = vessel_by_mmsi.get(evt.vessel_b_mmsi)
                    deleted_teleport_sts_events.append(
                        {
                            "id": str(evt.id),
                            "reason": reason,
                            "vessel_a_mmsi": evt.vessel_a_mmsi,
                            "vessel_b_mmsi": evt.vessel_b_mmsi,
                            "vessel_a_name": getattr(va, "name", None) or getattr(evt, "vessel_a_name", None),
                            "vessel_b_name": getattr(vb, "name", None) or getattr(evt, "vessel_b_name", None),
                            "lat": getattr(evt, "lat", None),
                            "lon": getattr(evt, "lon", None),
                        }
                    )

    if not dry_run and deleted_sts_ids:
        for start in range(0, len(deleted_sts_ids), 1000):
            chunk = deleted_sts_ids[start : start + 1000]
            await db.execute(
                delete(STSEvent)
                .where(STSEvent.id.in_(chunk))
                .execution_options(synchronize_session=False)
            )

    downstream_rows_purged = sum(bad_mmsi_purge_counts.values())
    total_resolved = (
        len(repaired_hijacked_vessels)
        + len(retired_duplicate_imo_vessels)
        + len(cleared_stale_imo_vessels)
        + len(retired_synthetic_vessels)
        + len(retired_duplicate_synthetic_vessels)
        + len(retired_proximity_duplicates)
        + len(deleted_self_sts_events)
        + len(deleted_bad_mmsi_sts_events)
        + len(deleted_spoofing_sts_events)
        + len(deleted_teleport_sts_events)
    )

    if not dry_run and (
        repaired_hijacked_vessels
        or retired_mmsis
        or cleared_stale_imo_vessels
        or deleted_sts_ids
        or hormuz_positions_deleted > 0
        or downstream_rows_purged > 0
    ):
        await db.commit()

    summary = {
        "dry_run": dry_run,
        "retired_count": len(retired_synthetic_vessels),
        "deleted_sts_count": len(deleted_self_sts_events),
        "retired_synthetic_vessels": retired_synthetic_vessels,
        "deleted_self_sts_events": deleted_self_sts_events,
        "deleted_bad_mmsi_sts_count": len(deleted_bad_mmsi_sts_events),
        "deleted_bad_mmsi_sts_events": deleted_bad_mmsi_sts_events[:50],
        "deleted_spoofing_sts_count": len(deleted_spoofing_sts_events),
        "deleted_spoofing_sts_events": deleted_spoofing_sts_events[:50],
        "deleted_teleport_sts_count": len(deleted_teleport_sts_events),
        "deleted_teleport_sts_events": deleted_teleport_sts_events[:50],
        "bad_mmsi_downstream_purged": bad_mmsi_purge_counts,
        "repaired_hijacked_count": len(repaired_hijacked_vessels),
        "repaired_hijacked_vessels": repaired_hijacked_vessels,
        "retired_duplicate_imo_count": len(retired_duplicate_imo_vessels),
        "retired_duplicate_imo_vessels": retired_duplicate_imo_vessels,
        "cleared_stale_imo_count": len(cleared_stale_imo_vessels),
        "cleared_stale_imo_vessels": cleared_stale_imo_vessels,
        "retired_duplicate_synthetic_count": len(retired_duplicate_synthetic_vessels),
        "retired_duplicate_synthetic_vessels": retired_duplicate_synthetic_vessels,
        "retired_proximity_count": len(retired_proximity_duplicates),
        "retired_proximity_duplicates": retired_proximity_duplicates,
        "hormuz_positions_deleted": hormuz_positions_deleted,
        "hormuz_positions_skipped_compressed": hormuz_positions_skipped_compressed,
        "total_retired_mmsis": len(retired_mmsis),
        "total_resolved": total_resolved,
    }
    logger.info(
        "Duplicate vessel cleanup complete (dry_run=%s): hijacks=%d dup_imo=%d stale_imo=%d syn_real=%d syn_syn=%d prox=%d self_sts=%d bad_mmsi_sts=%d spoof_sts=%d teleport_sts=%d downstream=%d",
        dry_run,
        len(repaired_hijacked_vessels),
        len(retired_duplicate_imo_vessels),
        len(cleared_stale_imo_vessels),
        len(retired_synthetic_vessels),
        len(retired_duplicate_synthetic_vessels),
        len(retired_proximity_duplicates),
        len(deleted_self_sts_events),
        len(deleted_bad_mmsi_sts_events),
        len(deleted_spoofing_sts_events),
        len(deleted_teleport_sts_events),
        downstream_rows_purged,
    )
    return summary


class VesselDedupAuditWorker:
    """Periodic self-healing worker that cleans duplicate/hijacked vessels and audits uniqueness."""

    async def run_once(self) -> dict[str, Any]:
        """Run one cleanup + verification cycle with bounded deadlock retries."""

        async def _cleanup() -> dict[str, Any]:
            async with async_session() as session:
                return await cleanup_duplicate_vessels(session, dry_run=False)

        cleanup_summary = await run_with_deadlock_retry(
            _cleanup,
            label="vessel_dedup_audit_cleanup",
        )
        async with async_session() as session:
            audit_report = await verify_vessel_uniqueness(session, active_within_hours=24)

        if audit_report["status"] == "PASS":
            logger.info(
                "Vessel uniqueness audit PASS: checked=%d total_resolved=%d",
                audit_report["active_vessels_checked"],
                cleanup_summary["total_resolved"],
            )
        else:
            logger.warning(
                "Vessel uniqueness audit FAIL: violations=%d counts=%s resolved=%d",
                audit_report["total_violations"],
                audit_report["counts"],
                cleanup_summary["total_resolved"],
            )
        return {"cleanup": cleanup_summary, "audit": audit_report}

    async def run_periodic(
        self,
        interval_seconds: int = 1800,
        initial_delay_seconds: int = 120,
    ) -> None:
        """Run periodic vessel uniqueness audit and cleanup every 30 minutes."""
        try:
            if initial_delay_seconds > 0:
                await asyncio.sleep(initial_delay_seconds)
            while True:
                try:
                    await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.error(f"Vessel dedup audit cycle failed: {exc}")
                await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            logger.info("Vessel dedup audit worker cancelled")
