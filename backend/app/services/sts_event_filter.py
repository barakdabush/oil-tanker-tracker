"""The one rule for which stored STS events count as real ship-to-ship transfers.

The STS detector stores every close encounter it sees, and its rules have tightened over
time (Dec 4: no more in-port / short-vessel encounters). Old rows are never rewritten, so
every reader must apply the same read-time filters:

1. commercial tankers on both sides,
2. offshore (not inside a berth/anchorage polygon or near an oil terminal / UN/LOCODE port),
   except large pairs the detector saw swinging at anchor (``detection_rule="anchorage"``),
3. no self-pairs (two MMSIs on one hull) or retired synthetic IDs,
4. no GNSS spoofing-sink bursts,
5. one event per meeting: repeat recordings of one pair are joined (optional), see
   ``app.services.sts_meetings``.

The alerts API and the daily market snapshot both use :func:`load_valid_sts_events`, so the
Alerts page, the Market correlations and the forecast all see the same counts.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Port, STSEvent, Vessel
from app.schemas import STSEventResponse
from app.utils.port_zones import ParsedZone, parse_geojson_zone

PortContext = tuple[list[tuple[float, float]], list[tuple[Optional[ParsedZone], Optional[ParsedZone]]]]


async def load_port_context(db: AsyncSession) -> PortContext:
    """Oil-port points and berth/anchorage polygons used by the offshore check."""
    port_rows = (
        await db.execute(
            select(
                Port.latitude,
                Port.longitude,
                func.ST_AsGeoJSON(Port.berth_boundary).label("berth_geojson"),
                func.ST_AsGeoJSON(Port.anchorage_boundary).label("anchorage_geojson"),
            )
        )
    ).all()
    oil_ports = [
        (r.latitude, r.longitude)
        for r in port_rows
        if r.latitude is not None and r.longitude is not None
    ]
    port_zones = [
        (
            parse_geojson_zone(r.berth_geojson) if r.berth_geojson else None,
            parse_geojson_zone(r.anchorage_geojson) if r.anchorage_geojson else None,
        )
        for r in port_rows
        if r.berth_geojson or r.anchorage_geojson
    ]
    return oil_ports, port_zones


async def load_valid_sts_events(
    db: AsyncSession,
    *,
    start: datetime,
    end: Optional[datetime] = None,
    statuses: Optional[Sequence[str]] = None,
    deduplicate: bool = True,
    limit: Optional[int] = None,
    fetch_limit: Optional[int] = None,
    port_context: Optional[PortContext] = None,
    comparable_only: bool = False,
) -> list[STSEventResponse]:
    """STS events starting in ``(start, end)`` that pass every read-time filter, newest first.

    ``fetch_limit`` caps the raw rows read (the API uses it to bound latency); leave it unset
    when counting. ``port_context`` lets a caller that runs many windows load ports once.
    ``comparable_only`` keeps only the original contact rule, so a time series stays consistent.
    """
    from sqlalchemy.orm import aliased

    from app.config import settings
    from app.services.hormuz_now_ingestion import is_self_sts_pair
    from app.services.sts_detector import is_in_or_near_port
    from app.utils.port_zones import commercial_tanker_filter
    from app.utils.sts_spoofing import (
        compute_bbox_deltas,
        find_spoofing_sink_sts_event_ids,
        lon_bbox_ranges,
    )

    va = aliased(Vessel)
    vb = aliased(Vessel)
    query = (
        select(STSEvent)
        .outerjoin(va, va.mmsi == STSEvent.vessel_a_mmsi)
        .outerjoin(vb, vb.mmsi == STSEvent.vessel_b_mmsi)
        .where(
            STSEvent.start_time > start,
            commercial_tanker_filter(va),
            commercial_tanker_filter(vb),
        )
    )
    if end is not None:
        query = query.where(STSEvent.start_time < end)

    allowed_statuses = list(statuses) if statuses else None
    if allowed_statuses:
        if len(allowed_statuses) > 1:
            query = query.where(STSEvent.status.in_(allowed_statuses))
        else:
            query = query.where(STSEvent.status == allowed_statuses[0])

    # Keep a generous floor so spoofing bursts cannot starve small dashboard limits,
    # while preserving SQL status filtering so ?status=confirmed never starves behind
    # hundreds of newer detected rows.
    query = query.order_by(desc(STSEvent.start_time))
    if fetch_limit is not None:
        query = query.limit(fetch_limit)
    result = await db.execute(query)
    events = result.scalars().all()

    if port_context is None:
        port_context = await load_port_context(db)
    oil_ports, port_zones = port_context

    # Step 1: Remove in-port false positives and normalize port distances.
    offshore_events: list[STSEventResponse] = []
    for e in events:
        true_dist: Optional[float] = None
        if e.lat is not None and e.lon is not None:
            near_port, min_dist = is_in_or_near_port(
                e.lat,
                e.lon,
                oil_ports=oil_ports,
                port_zones=port_zones,
            )
            # Anchorage events were already checked to be large tankers swinging at anchor.
            if near_port and getattr(e, "detection_rule", None) != "anchorage":
                continue
            if min_dist < float("inf"):
                true_dist = round(min_dist, 2)

        resp = STSEventResponse.model_validate(e)
        if comparable_only and resp.detection_rule not in (None, "contact"):
            continue
        if true_dist is not None and (
            resp.distance_from_port_km is None or true_dist < resp.distance_from_port_km
        ):
            resp.distance_from_port_km = true_dist
        offshore_events.append(resp)

    # When filtering by a narrow status subset (e.g. ?status=confirmed), load nearby commercial
    # sibling events of any non-dismissed status within the spoofing window so a mixed
    # confirmed+detected burst is still caught. Skip when allowed_statuses already covers all
    # active non-dismissed statuses (e.g. MapView's ?status=detected,ongoing,confirmed).
    _ACTIVE_STS_STATUSES = {"detected", "ongoing", "confirmed"}
    sibling_context: list[STSEvent] = []
    needs_sibling_context = bool(
        allowed_statuses
        and offshore_events
        and not _ACTIVE_STS_STATUSES.issubset(set(allowed_statuses))
    )
    if needs_sibling_context:
        window_delta = timedelta(hours=settings.STS_SPOOFING_SINK_WINDOW_HOURS)
        overlap_pad_delta = timedelta(seconds=settings.STS_SPOOFING_SINK_OVERLAP_PAD_S)
        max_sink_radius_m = max(
            settings.STS_SPOOFING_SINK_RADIUS_M,
            settings.STS_SPOOFING_SINK_TIGHT_RADIUS_M,
        )
        fetched_ids = {item.id for item in offshore_events}
        # Merge items sharing a coarse (~200 m, 1 h) bucket into a single bounding envelope
        # so SQL OR fanout stays compact with ZERO spatial or temporal under-coverage.
        bucket_envelopes: dict[tuple[int, int, int], list] = {}
        for item in offshore_events:
            if item.lat is None or item.lon is None or item.start_time is None:
                continue
            item_end = item.end_time or item.start_time
            bucket_key = (
                round(item.lat * 500),
                round(item.lon * 500),
                int(item.start_time.timestamp() // 3600),
            )
            env = bucket_envelopes.get(bucket_key)
            if env is None:
                bucket_envelopes[bucket_key] = [
                    item.lat, item.lat, item.lon, item.lon, item.start_time, item_end
                ]
            else:
                env[0] = min(env[0], item.lat)
                env[1] = max(env[1], item.lat)
                env[2] = min(env[2], item.lon)
                env[3] = max(env[3], item.lon)
                env[4] = min(env[4], item.start_time)
                env[5] = max(env[5], item_end)

        sibling_filters = []
        for min_lat, max_lat, min_lon, max_lon, min_start, max_end in bucket_envelopes.values():
            lat_d, lon_d = compute_bbox_deltas(max(abs(min_lat), abs(max_lat)), max_sink_radius_m)
            lon_ranges = (
                lon_bbox_ranges(min_lon, lon_d)
                if min_lon == max_lon
                else lon_bbox_ranges((min_lon + max_lon) / 2.0, ((max_lon - min_lon) / 2.0) + lon_d)
            )
            lon_clause = or_(*(STSEvent.lon.between(lo, hi) for lo, hi in lon_ranges))
            sibling_filters.append(
                and_(
                    STSEvent.lat.between(min_lat - lat_d, max_lat + lat_d),
                    lon_clause,
                    or_(
                        STSEvent.start_time.between(
                            min_start - window_delta,
                            max_end + window_delta,
                        ),
                        and_(
                            STSEvent.end_time >= min_start - overlap_pad_delta,
                            STSEvent.start_time <= max_end + overlap_pad_delta,
                        ),
                    ),
                )
            )
        if sibling_filters:
            sib_va = aliased(Vessel)
            sib_vb = aliased(Vessel)
            sibling_rows = (
                await db.execute(
                    select(STSEvent)
                    .outerjoin(sib_va, sib_va.mmsi == STSEvent.vessel_a_mmsi)
                    .outerjoin(sib_vb, sib_vb.mmsi == STSEvent.vessel_b_mmsi)
                    .where(
                        STSEvent.id.notin_(fetched_ids),
                        STSEvent.status != "dismissed",
                        commercial_tanker_filter(sib_va),
                        commercial_tanker_filter(sib_vb),
                        or_(*sibling_filters),
                    )
                )
            ).scalars().all()
            sibling_context = [row for row in sibling_rows if row.id not in fetched_ids]

    # Step 2: Enrich vessel metadata and remove self-STS duplicate pairs BEFORE spoofing classification
    # so duplicate MMSIs on one physical hull are collapsed rather than counted as extra vessels.
    meta_map: dict[int, object] = {}
    if offshore_events:
        mmsis = {
            mmsi
            for item in (*offshore_events, *sibling_context)
            for mmsi in (item.vessel_a_mmsi, item.vessel_b_mmsi)
            if mmsi
        }
        if mmsis:
            try:
                from app.services.hormuz_now_ingestion import is_synthetic_mmsi

                vessel_rows = (
                    await db.execute(
                        select(
                            Vessel.mmsi,
                            Vessel.name,
                            Vessel.imo,
                            Vessel.length,
                            Vessel.dwt,
                            Vessel.flag,
                            Vessel.last_lat,
                            Vessel.last_lon,
                        ).where(Vessel.mmsi.in_(mmsis))
                    )
                ).all()
                meta_map = {
                    int(r.mmsi): r for r in vessel_rows if hasattr(r, "mmsi")
                }

                def _is_retired_synthetic(meta: object) -> bool:
                    return (
                        meta is not None
                        and is_synthetic_mmsi(int(meta.mmsi))
                        and hasattr(meta, "last_lat")
                        and meta.last_lat is None
                        and getattr(meta, "last_lon", None) is None
                    )

                def _is_self(evt_obj: object, name_a: Optional[str] = None, name_b: Optional[str] = None) -> bool:
                    va_meta = meta_map.get(evt_obj.vessel_a_mmsi)
                    vb_meta = meta_map.get(evt_obj.vessel_b_mmsi)
                    return is_self_sts_pair(
                        evt_obj.vessel_a_mmsi,
                        evt_obj.vessel_b_mmsi,
                        imo_a=getattr(va_meta, "imo", None),
                        imo_b=getattr(vb_meta, "imo", None),
                        name_a=name_a if name_a is not None else getattr(va_meta, "name", None),
                        name_b=name_b if name_b is not None else getattr(vb_meta, "name", None),
                        length_a=getattr(va_meta, "length", None),
                        length_b=getattr(vb_meta, "length", None),
                        dwt_a=getattr(va_meta, "dwt", None),
                        dwt_b=getattr(vb_meta, "dwt", None),
                        flag_a=getattr(va_meta, "flag", None),
                        flag_b=getattr(vb_meta, "flag", None),
                    )

                cleaned_events: list[STSEventResponse] = []
                for item in offshore_events:
                    va_meta = meta_map.get(item.vessel_a_mmsi)
                    vb_meta = meta_map.get(item.vessel_b_mmsi)
                    if _is_retired_synthetic(va_meta) or _is_retired_synthetic(vb_meta):
                        continue
                    if va_meta is not None:
                        item.vessel_a_name = va_meta.name
                    if vb_meta is not None:
                        item.vessel_b_name = vb_meta.name
                    if _is_self(item, item.vessel_a_name, item.vessel_b_name):
                        continue
                    cleaned_events.append(item)
                offshore_events = cleaned_events
                if sibling_context:
                    sibling_context = [
                        row
                        for row in sibling_context
                        if not _is_self(row)
                        and not _is_retired_synthetic(meta_map.get(row.vessel_a_mmsi))
                        and not _is_retired_synthetic(meta_map.get(row.vessel_b_mmsi))
                    ]
            except Exception:
                pass

    # Step 3: Filter GNSS spoofing-sink bursts before pair deduplication.
    spoof_inputs = [*offshore_events, *sibling_context]
    if len(spoof_inputs) >= 2:
        spoofing_ids = find_spoofing_sink_sts_event_ids(
            spoof_inputs,
            vessels_by_mmsi=meta_map or None,
        )
        if spoofing_ids:
            offshore_events = [item for item in offshore_events if item.id not in spoofing_ids]

    # Step 4: One event per meeting, then slice to limit.
    if deduplicate:
        offshore_events = await _join_meetings(db, offshore_events, start, allowed_statuses)
    return offshore_events if limit is None else offshore_events[:limit]


async def _join_meetings(
    db: AsyncSession, events: Sequence[STSEventResponse], since: datetime, statuses: Optional[Sequence[str]]
) -> list[STSEventResponse]:
    """Replace the recordings of one meeting by a single event; newest first, like ``events``."""
    from app.services.sts_meetings import (
        ShipLinks, combine_recordings, group_recordings, load_earlier_events, load_recordings, load_ship_links,
    )

    listed = {e.id: e for e in events}
    unchecked = [e for e in events if e.meeting_id is None]
    links = await load_ship_links(db) if unchecked else ShipLinks({})
    earlier = await load_earlier_events(db, unchecked, links)
    recordings = await load_recordings(db, earlier | {e.meeting_id for e in events if e.meeting_id})
    checked = [row for rows in recordings.values() for row in rows]

    joined: list[STSEventResponse] = []
    for first_id, rows in group_recordings([*checked, *unchecked], links).items():
        shown = [listed[row.id] for row in rows if row.id in listed]
        if not shown or rows[0].start_time <= since:
            continue  # Filtered out as a false alarm, or the meeting began before this period
        if all(e.meeting_id is None for e in shown):
            first_id, rows = shown[0].id, shown  # What came before was a false alarm
        whole = combine_recordings(first_id, rows)
        whole.distance_from_port_km = shown[-1].distance_from_port_km
        names = {
            mmsi: name for e in shown for mmsi, name in ((e.vessel_a_mmsi, e.vessel_a_name), (e.vessel_b_mmsi, e.vessel_b_name))
        }
        whole.vessel_a_name = names.get(whole.vessel_a_mmsi)
        whole.vessel_b_name = names.get(whole.vessel_b_mmsi)
        if not statuses or whole.status in statuses:
            joined.append(whole)
    return sorted(joined, key=lambda e: e.start_time, reverse=True)


def count_sts_by_day(events: Sequence[STSEventResponse], first: date, last: date) -> dict[date, tuple[int, int]]:
    """``{day: (events, confirmed)}`` for every UTC day in ``[first, last]``, by event start time.

    Dismissed events are not counted.
    """
    counts: dict[date, list[int]] = {}
    d = first
    while d <= last:
        counts[d] = [0, 0]
        d += timedelta(days=1)
    for e in events:
        if e.status == "dismissed" or e.start_time is None:
            continue
        bucket = counts.get(e.start_time.date())
        if bucket is None:
            continue
        bucket[0] += 1
        if e.status == "confirmed":
            bucket[1] += 1
    return {d: (c[0], c[1]) for d, c in counts.items()}
