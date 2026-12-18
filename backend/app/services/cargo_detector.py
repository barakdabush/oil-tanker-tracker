"""Cargo load/unload detection from completed tanker port calls.

Port calls come from `vessel_state_history`, which `VesselStateClassifier` keeps
using each port's berth / anchorage polygons (distance from the port where a port has
no polygons). For each completed call the detector compares the AIS draft reported
around arrival with the draft reported up to 12 hours after departure: deeper means
the tanker loaded, shallower that it discharged.

Every call is stored in `port_calls`, so calls seen and cargo measured can be counted
apart; calls that moved cargo also get a `cargo_events` row whose `created_at` is the
departure time, as the rest of the app reads `created_at` as the event time.
On its first run the detector rebuilds calls from the whole state history.
"""

import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, or_, select, text

from app.config import settings
from app.database import async_session
from app.models import CargoEvent, PortCall, Vessel, VesselStateHistory
from app.utils.cargo import estimate_cargo_volume, estimate_laden_barrels_from_dwt, is_draft_physically_valid
from app.utils.port_calls import (
    DEPARTURE_SETTLE,
    IN_PORT_STATES,
    LOADING,
    UNLOADING,
    PortCall as CallWindow,
    StateInterval,
    classify_call_cargo,
    group_port_calls,
)

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
LIVE_LOOKBACK = timedelta(days=3)
REBUILD_LOOKBACK = timedelta(days=60)
# Intervals this far before the window are read so a long call's arrival is found.
CALL_CONTEXT = timedelta(days=21)
MMSI_CHUNK = 300

# Where to read the draft "in" and "out" of a call
DRAFT_IN_BEFORE = timedelta(hours=72)  # latest draft from 72h before arrival ...
DRAFT_IN_AFTER = timedelta(hours=2)    # ... up to 2h after it
DRAFT_OUT_BEFORE = timedelta(hours=2)  # latest draft from 2h before departure ...
DRAFT_OUT_AFTER = timedelta(hours=12)  # ... up to 12h after it
# An event from the old distance-based detector this close to a call is the same call.
LEGACY_MATCH = timedelta(hours=12)

_DRAFTS_SQL = text("""
    SELECT c.idx,
        (SELECT p.draft FROM vessel_positions p
          WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time BETWEEN c.in_lo AND c.in_hi
          ORDER BY p.time DESC LIMIT 1) AS draft_in,
        (SELECT p.draft FROM vessel_positions p
          WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time BETWEEN c.out_lo AND c.out_hi
          ORDER BY p.time DESC LIMIT 1) AS draft_out
    FROM unnest(
        CAST(:idx AS int[]), CAST(:mmsi AS bigint[]),
        CAST(:in_lo AS timestamptz[]), CAST(:in_hi AS timestamptz[]),
        CAST(:out_lo AS timestamptz[]), CAST(:out_hi AS timestamptz[])
    ) AS c(idx, mmsi, in_lo, in_hi, out_lo, out_hi)
""")


class CargoDetector:
    """Turns completed port calls into port_calls rows and loading / unloading events."""

    async def run_periodic(self):
        """Detect every 10 minutes (after the state classifier has had a first pass)."""
        await asyncio.sleep(60)
        while True:
            try:
                await self.detect()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Cargo detection error: {type(e).__name__}: {e}")
            await asyncio.sleep(RUN_INTERVAL_SECONDS)

    async def detect(self, since: Optional[datetime] = None) -> dict[str, int]:
        """Record calls that departed since `since` (default: 3 days, or 60 on the first run)."""
        started = time.time()
        now = datetime.now(timezone.utc)
        stats: dict[str, int] = defaultdict(int)

        async with async_session() as session:
            if since is None:
                has_calls = (await session.execute(select(PortCall.id).limit(1))).first() is not None
                since = now - (LIVE_LOOKBACK if has_calls else REBUILD_LOOKBACK)

            mmsis = (
                await session.execute(
                    select(VesselStateHistory.mmsi)
                    .where(
                        and_(
                            VesselStateHistory.state.in_(IN_PORT_STATES),
                            VesselStateHistory.port_id.isnot(None),
                            VesselStateHistory.ended_at >= since,
                            VesselStateHistory.ended_at <= now - DEPARTURE_SETTLE,
                        )
                    )
                    .distinct()
                )
            ).scalars().all()

        for i in range(0, len(mmsis), MMSI_CHUNK):
            async with async_session() as session:
                await self._detect_chunk(session, list(mmsis[i : i + MMSI_CHUNK]), since, now, stats)
                await session.commit()

        logger.info(
            f"Cargo scan in {time.time() - started:.1f}s since {since:%Y-%m-%d %H:%M}: "
            f"{stats['calls']} new port calls ({stats['loading']} loading, {stats['unloading']} unloading, "
            f"{stats['no_change']} no draft change, {stats['no_draft']} no draft, {stats['legacy']} matched old events)"
        )
        return dict(stats)

    async def _detect_chunk(self, session, mmsis: list[int], since: datetime, now: datetime, stats) -> None:
        intervals = await self._load_intervals(session, mmsis, since)
        known = await self._known_calls(session, mmsis, since)

        new_calls: list[tuple[int, CallWindow]] = []
        for mmsi, ivs in intervals.items():
            for call in group_port_calls(ivs, now):
                if call.departure_time >= since and (mmsi, call.port_id, call.arrival_time) not in known:
                    new_calls.append((mmsi, call))
        if not new_calls:
            return

        vessels = {
            v.mmsi: v
            for v in (await session.execute(select(Vessel).where(Vessel.mmsi.in_({m for m, _ in new_calls})))).scalars()
        }
        drafts = await self._call_drafts(session, new_calls)
        legacy = await self._legacy_events(session, mmsis, since)

        for idx, (mmsi, call) in enumerate(new_calls):
            vessel = vessels.get(mmsi)
            length = getattr(vessel, "length", None)
            draft_in, draft_out = (
                d if is_draft_physically_valid(d, length) else None for d in drafts.get(idx, (None, None))
            )
            outcome = classify_call_cargo(draft_in, draft_out, settings.DRAFT_CHANGE_THRESHOLD_M)
            row = PortCall(
                mmsi=mmsi,
                port_id=call.port_id,
                arrival_time=call.arrival_time,
                berth_start=call.berth_start,
                departure_time=call.departure_time,
                draft_in=draft_in,
                draft_out=draft_out,
                outcome=outcome,
            )

            match = self._match_legacy(legacy, mmsi, call)
            if match is not None:
                row.cargo_event_id, row.outcome = match.id, match.event_type
                stats["legacy"] += 1
            elif outcome in (LOADING, UNLOADING) and vessel is not None:
                event = self._cargo_event(vessel, call, draft_in, draft_out, outcome)
                session.add(event)
                await session.flush([event])
                row.cargo_event_id = event.id
            session.add(row)
            stats["calls"] += 1
            stats[row.outcome] += 1

    async def _load_intervals(self, session, mmsis: list[int], since: datetime) -> dict[int, list[StateInterval]]:
        rows = (
            await session.execute(
                select(
                    VesselStateHistory.mmsi,
                    VesselStateHistory.state,
                    VesselStateHistory.port_id,
                    VesselStateHistory.started_at,
                    VesselStateHistory.ended_at,
                ).where(
                    and_(
                        VesselStateHistory.mmsi.in_(mmsis),
                        or_(VesselStateHistory.ended_at.is_(None), VesselStateHistory.ended_at >= since - CALL_CONTEXT),
                    )
                )
            )
        ).all()
        out: dict[int, list[StateInterval]] = defaultdict(list)
        for mmsi, state, port_id, started_at, ended_at in rows:
            out[mmsi].append(StateInterval(state, port_id, started_at, ended_at))
        return out

    async def _known_calls(self, session, mmsis: list[int], since: datetime) -> set[tuple]:
        rows = await session.execute(
            select(PortCall.mmsi, PortCall.port_id, PortCall.arrival_time).where(
                and_(PortCall.mmsi.in_(mmsis), PortCall.departure_time >= since - CALL_CONTEXT)
            )
        )
        return {tuple(r) for r in rows.all()}

    async def _call_drafts(self, session, calls: list[tuple[int, CallWindow]]) -> dict[int, tuple]:
        """`{index in calls: (draft_in, draft_out)}` in one query."""
        params = {
            "idx": list(range(len(calls))),
            "mmsi": [m for m, _ in calls],
            "in_lo": [c.arrival_time - DRAFT_IN_BEFORE for _, c in calls],
            "in_hi": [c.arrival_time + DRAFT_IN_AFTER for _, c in calls],
            "out_lo": [c.departure_time - DRAFT_OUT_BEFORE for _, c in calls],
            "out_hi": [c.departure_time + DRAFT_OUT_AFTER for _, c in calls],
        }
        rows = await session.execute(_DRAFTS_SQL, params)
        return {r.idx: (r.draft_in, r.draft_out) for r in rows}

    async def _legacy_events(self, session, mmsis: list[int], since: datetime) -> dict[int, list]:
        """Events from the old distance-based detector that no port call links to yet."""
        linked = select(PortCall.cargo_event_id).where(PortCall.cargo_event_id.isnot(None))
        rows = (
            await session.execute(
                select(CargoEvent.id, CargoEvent.mmsi, CargoEvent.port_id, CargoEvent.event_type, CargoEvent.departure_time)
                .where(
                    and_(
                        CargoEvent.mmsi.in_(mmsis),
                        CargoEvent.departure_time >= since - CALL_CONTEXT,
                        CargoEvent.id.not_in(linked),
                    )
                )
            )
        ).all()
        out: dict[int, list] = defaultdict(list)
        for r in rows:
            out[r.mmsi].append(r)
        return out

    @staticmethod
    def _match_legacy(legacy: dict[int, list], mmsi: int, call: CallWindow):
        for ev in legacy.get(mmsi, ()):
            if (
                ev.port_id == call.port_id
                and ev.departure_time is not None
                and call.arrival_time <= ev.departure_time <= call.departure_time + LEGACY_MATCH
            ):
                legacy[mmsi].remove(ev)
                return ev
        return None

    @staticmethod
    def _cargo_event(vessel: Vessel, call: CallWindow, draft_in: float, draft_out: float, outcome: str) -> CargoEvent:
        change = draft_out - draft_in
        volume = estimate_cargo_volume(vessel.length, vessel.beam, change)
        capacity = estimate_laden_barrels_from_dwt(vessel.dwt, length_m=vessel.length, beam_m=vessel.beam)
        if capacity:
            volume = min(volume, capacity)
        return CargoEvent(
            mmsi=vessel.mmsi,
            port_id=call.port_id,
            event_type=outcome,
            arrival_time=call.arrival_time,
            departure_time=call.departure_time,
            draft_arrival=draft_in,
            draft_departure=draft_out,
            draft_change=change,
            estimated_volume_barrels=volume or None,
            confidence=0.8 if abs(change) > 1.0 else 0.5,
            created_at=call.departure_time,
        )
