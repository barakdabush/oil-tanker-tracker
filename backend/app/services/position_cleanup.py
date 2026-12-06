"""Backward cleanup for corrupted / spoofed AIS vessel positions in the database.

Usage (CLI):
    python -m app.services.position_cleanup --dry-run
    python -m app.services.position_cleanup --mmsi 352002032
    python -m app.services.position_cleanup
"""

import argparse
import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import AISGap, ChokepointTransit, STSEvent, Vessel, VesselPosition
from app.services.hormuz_now_ingestion import (
    SYNTHETIC_MMSI_BASE,
    are_likely_same_vessel,
    normalize_vessel_name,
)
from app.utils.geo import (
    MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
    POSITION_JITTER_GRACE_KM,
    despike_positions,
    haversine_km,
    is_plausible_move,
    is_valid_coordinate,
)

logger = logging.getLogger(__name__)

DELETE_BATCH_SIZE = 500


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _is_compressed_chunk_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "compressed" in msg or "hypertable" in msg


def _vessel_last_position_needs_repair(
    vessel: Vessel,
    latest_clean: Any,
    *,
    max_speed_knots: float = MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
    jitter_km: float = POSITION_JITTER_GRACE_KM,
) -> bool:
    """Return True if vessels.last_lat/last_lon is invalid or disagrees implausibly with latest_clean."""
    if not is_valid_coordinate(vessel.last_lat, vessel.last_lon):
        return True
    if vessel.last_seen is None:
        return True

    dist_km = haversine_km(
        latest_clean.latitude,
        latest_clean.longitude,
        vessel.last_lat,
        vessel.last_lon,
    )
    if dist_km <= jitter_km:
        return False

    if _ensure_utc(vessel.last_seen) <= _ensure_utc(latest_clean.time):
        return True

    return not is_plausible_move(
        latest_clean.latitude,
        latest_clean.longitude,
        latest_clean.time,
        vessel.last_lat,
        vessel.last_lon,
        vessel.last_seen,
        max_speed_knots=max_speed_knots,
        jitter_km=jitter_km,
    )


async def _delete_rejected_times(
    db: AsyncSession,
    mmsi: int,
    rejected_times: list[datetime],
) -> tuple[int, int]:
    """Delete rejected position rows in batches, safely handling TimescaleDB compressed chunks.

    Returns ``(deleted_count, skipped_compressed_count)``.
    """
    deleted = 0
    skipped_compressed = 0

    for i in range(0, len(rejected_times), DELETE_BATCH_SIZE):
        batch_times = rejected_times[i : i + DELETE_BATCH_SIZE]
        stmt = (
            delete(VesselPosition)
            .where(
                VesselPosition.mmsi == mmsi,
                VesselPosition.time.in_(batch_times),
            )
            .execution_options(synchronize_session=False)
        )
        try:
            async with db.begin_nested():
                await db.execute(stmt)
            deleted += len(batch_times)
        except DBAPIError as exc:
            if not _is_compressed_chunk_error(exc):
                raise
            # Batch touched at least one compressed TimescaleDB chunk: retry row-by-row
            # so all uncompressed rows are still deleted cleanly without aborting the tx.
            for ts in batch_times:
                single_stmt = (
                    delete(VesselPosition)
                    .where(
                        VesselPosition.mmsi == mmsi,
                        VesselPosition.time == ts,
                    )
                    .execution_options(synchronize_session=False)
                )
                try:
                    async with db.begin_nested():
                        await db.execute(single_stmt)
                    deleted += 1
                except DBAPIError as row_exc:
                    if _is_compressed_chunk_error(row_exc):
                        skipped_compressed += 1
                    else:
                        raise

    return deleted, skipped_compressed


async def cleanup_corrupted_positions(
    db: AsyncSession,
    *,
    mmsi: Optional[int] = None,
    dry_run: bool = False,
    max_speed_knots: float = MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
) -> dict:
    """Scan vessel_positions for invalid/teleport spikes, delete them, and repair vessels.last_*.

    When ``dry_run=True``, computes exact counts without modifying the database.
    """
    vessel_query = select(Vessel).order_by(Vessel.mmsi.asc())
    if mmsi is not None:
        vessel_query = vessel_query.where(Vessel.mmsi == mmsi)

    vessels = list((await db.execute(vessel_query)).scalars().all())

    vessels_scanned = 0
    vessels_affected = 0
    positions_deleted = 0
    positions_skipped_compressed = 0
    vessels_repaired = 0
    affected_mmsis: list[int] = []

    for vessel in vessels:
        vessels_scanned += 1
        pos_result = await db.execute(
            select(
                VesselPosition.time,
                VesselPosition.latitude,
                VesselPosition.longitude,
                VesselPosition.speed,
                VesselPosition.course,
                VesselPosition.source,
            )
            .where(VesselPosition.mmsi == vessel.mmsi)
            .order_by(VesselPosition.time.asc())
        )
        rows = list(pos_result.all())

        clean, rejected = despike_positions(rows, max_speed_knots=max_speed_knots)
        vessel_changed = False

        if rejected:
            vessel_changed = True
            if dry_run:
                positions_deleted += len(rejected)
            else:
                deleted, skipped = await _delete_rejected_times(
                    db, vessel.mmsi, [r.time for r in rejected]
                )
                positions_deleted += deleted
                positions_skipped_compressed += skipped

        if clean:
            latest_clean = clean[-1]
            if _vessel_last_position_needs_repair(
                vessel, latest_clean, max_speed_knots=max_speed_knots
            ):
                vessel_changed = True
                vessels_repaired += 1
                if not dry_run:
                    vessel.last_lat = latest_clean.latitude
                    vessel.last_lon = latest_clean.longitude
                    vessel.last_seen = latest_clean.time
                    vessel.last_speed = latest_clean.speed
                    vessel.last_course = latest_clean.course
                    if latest_clean.source:
                        vessel.last_source = latest_clean.source
        elif not is_valid_coordinate(vessel.last_lat, vessel.last_lon) and (
            vessel.last_lat is not None or vessel.last_lon is not None
        ):
            vessel_changed = True
            vessels_repaired += 1
            if not dry_run:
                vessel.last_lat = None
                vessel.last_lon = None

        if vessel_changed:
            vessels_affected += 1
            if len(affected_mmsis) < 100:
                affected_mmsis.append(vessel.mmsi)

    if not dry_run and (positions_deleted > 0 or vessels_repaired > 0):
        await db.commit()

    summary = {
        "dry_run": dry_run,
        "mmsi": mmsi,
        "vessels_scanned": vessels_scanned,
        "vessels_affected": vessels_affected,
        "positions_deleted": positions_deleted,
        "positions_skipped_compressed": positions_skipped_compressed,
        "vessels_repaired": vessels_repaired,
        "affected_mmsis_sample": affected_mmsis,
    }
    logger.info(f"Position cleanup complete: {summary}")
    return summary


async def cleanup_synthetic_duplicates(
    db: AsyncSession,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Retire synthetic 990M+ ghost vessels that duplicate a real vessel and remove self-STS rows.

    Does NOT delete rows from ``vessels`` (which is FK-referenced by compressed TimescaleDB chunks
    on ``vessel_positions``). Instead clears ``last_lat`` / ``last_lon`` / ``operational_state`` on
    matched synthetic records and backfills missing ``flag`` / ``dwt`` / ``length`` onto the real hull.
    """
    syn_vessels = list(
        (
            await db.execute(
                select(Vessel).where(
                    Vessel.mmsi >= SYNTHETIC_MMSI_BASE,
                    Vessel.last_lat.isnot(None),
                    Vessel.last_lon.isnot(None),
                )
            )
        )
        .scalars()
        .all()
    )
    real_vessels = list(
        (
            await db.execute(
                select(Vessel).where(
                    Vessel.mmsi < SYNTHETIC_MMSI_BASE,
                    Vessel.name.isnot(None),
                )
            )
        )
        .scalars()
        .all()
    )

    vessel_by_mmsi: dict[int, Vessel] = {v.mmsi: v for v in real_vessels}
    for v in syn_vessels:
        vessel_by_mmsi[v.mmsi] = v

    retired_list: list[dict[str, Any]] = []
    retired_mmsis: list[int] = []
    real_entries = [(real, normalize_vessel_name(real.name)) for real in real_vessels]

    for syn in syn_vessels:
        best_real: Optional[Vessel] = None
        best_dist_km = float("inf")
        syn_valid = is_valid_coordinate(syn.last_lat, syn.last_lon)
        syn_norm = normalize_vessel_name(syn.name)

        for real, real_norm in real_entries:
            same_imo = bool(syn.imo and real.imo and syn.imo == real.imo)
            name_candidate = bool(syn_norm and real_norm) and (
                syn_norm == real_norm
                or (
                    min(len(syn_norm), len(real_norm)) >= 4
                    and (syn_norm in real_norm or real_norm in syn_norm)
                )
            )
            if not (same_imo or name_candidate):
                continue

            if not are_likely_same_vessel(
                syn.mmsi,
                real.mmsi,
                imo_a=syn.imo,
                imo_b=real.imo,
                name_a=syn.name,
                name_b=real.name,
                length_a=syn.length,
                length_b=real.length,
            ):
                continue

            dist_km = 0.0
            if syn_valid and is_valid_coordinate(real.last_lat, real.last_lon):
                dist_km = haversine_km(syn.last_lat, syn.last_lon, real.last_lat, real.last_lon)
                dt_hours = (
                    abs((_ensure_utc(syn.last_seen) - _ensure_utc(real.last_seen)).total_seconds()) / 3600.0
                    if syn.last_seen and real.last_seen
                    else 0.0
                )
                max_km = max(150.0, min(dt_hours * 30.0, 3500.0))
                if dist_km > max_km:
                    continue

            if best_real is None or dist_km < best_dist_km:
                best_real = real
                best_dist_km = dist_km

        if best_real is None:
            continue

        retired_mmsis.append(syn.mmsi)
        retired_list.append(
            {
                "synthetic_mmsi": syn.mmsi,
                "synthetic_name": syn.name,
                "real_mmsi": best_real.mmsi,
                "real_name": best_real.name,
                "distance_km": round(best_dist_km, 3),
            }
        )

        if not dry_run:
            if not getattr(best_real, "flag", None) and getattr(syn, "flag", None):
                best_real.flag = syn.flag
            if not getattr(best_real, "dwt", None) and getattr(syn, "dwt", None):
                best_real.dwt = syn.dwt
            if not getattr(best_real, "length", None) and getattr(syn, "length", None):
                best_real.length = syn.length
            syn.last_lat = None
            syn.last_lon = None
            syn.operational_state = None

    if not dry_run and retired_mmsis:
        now_utc = datetime.now(timezone.utc)
        await db.execute(
            update(AISGap)
            .where(
                AISGap.mmsi.in_(retired_mmsis),
                AISGap.status.in_(("monitoring", "dark", "extended_dark")),
            )
            .values(status="resolved", gap_end=now_utc)
        )
        try:
            async with db.begin_nested():
                await db.execute(
                    update(ChokepointTransit)
                    .where(
                        ChokepointTransit.mmsi.in_(retired_mmsis),
                        ChokepointTransit.exit_time.is_(None),
                    )
                    .values(exit_time=now_utc)
                )
        except DBAPIError as exc:
            if not _is_compressed_chunk_error(exc):
                raise

    all_sts = list((await db.execute(select(STSEvent))).scalars().all())
    missing_mmsis = {
        m
        for evt in all_sts
        for m in (evt.vessel_a_mmsi, evt.vessel_b_mmsi)
        if m and m not in vessel_by_mmsi
    }
    if missing_mmsis:
        extra_vessels = (
            await db.execute(select(Vessel).where(Vessel.mmsi.in_(missing_mmsis)))
        ).scalars().all()
        for v in extra_vessels:
            vessel_by_mmsi[v.mmsi] = v

    deleted_sts_list: list[dict[str, Any]] = []
    deleted_sts_ids: list[Any] = []
    for evt in all_sts:
        va = vessel_by_mmsi.get(evt.vessel_a_mmsi)
        vb = vessel_by_mmsi.get(evt.vessel_b_mmsi)
        if are_likely_same_vessel(
            evt.vessel_a_mmsi,
            evt.vessel_b_mmsi,
            imo_a=getattr(va, "imo", None),
            imo_b=getattr(vb, "imo", None),
            name_a=getattr(va, "name", None),
            name_b=getattr(vb, "name", None),
            length_a=getattr(va, "length", None),
            length_b=getattr(vb, "length", None),
        ):
            deleted_sts_ids.append(evt.id)
            deleted_sts_list.append(
                {
                    "id": str(evt.id),
                    "vessel_a_mmsi": evt.vessel_a_mmsi,
                    "vessel_b_mmsi": evt.vessel_b_mmsi,
                    "vessel_a_name": getattr(va, "name", None),
                    "vessel_b_name": getattr(vb, "name", None),
                }
            )

    if not dry_run and deleted_sts_ids:
        await db.execute(
            delete(STSEvent)
            .where(STSEvent.id.in_(deleted_sts_ids))
            .execution_options(synchronize_session=False)
        )

    if not dry_run and (retired_mmsis or deleted_sts_ids):
        await db.commit()

    summary = {
        "dry_run": dry_run,
        "retired_count": len(retired_list),
        "deleted_sts_count": len(deleted_sts_list),
        "retired_synthetic_vessels": retired_list,
        "deleted_self_sts_events": deleted_sts_list,
    }
    logger.info(
        f"Synthetic duplicate cleanup complete (dry_run={dry_run}): "
        f"retired={len(retired_list)}, deleted_sts={len(deleted_sts_list)}"
    )
    return summary


async def _run_cli(mmsi: Optional[int], dry_run: bool, max_speed_knots: float) -> None:
    async with async_session() as session:
        result = await cleanup_corrupted_positions(
            session,
            mmsi=mmsi,
            dry_run=dry_run,
            max_speed_knots=max_speed_knots,
        )
    print(result)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clean corrupted/spoofed AIS positions and repair vessels.last_lat/last_lon."
    )
    parser.add_argument("--mmsi", type=int, default=None, help="Limit cleanup to a single MMSI")
    parser.add_argument("--dry-run", action="store_true", help="Report what would be cleaned without modifying DB")
    parser.add_argument(
        "--max-speed-knots",
        type=float,
        default=MAX_PLAUSIBLE_TANKER_SPEED_KNOTS,
        help=f"Maximum plausible implied speed in knots (default: {MAX_PLAUSIBLE_TANKER_SPEED_KNOTS})",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_run_cli(args.mmsi, args.dry_run, args.max_speed_knots))


if __name__ == "__main__":
    main()
