"""Cargo load/unload detection from completed tanker port calls.

Port calls come from `vessel_state_history`, which `VesselStateClassifier` keeps
using each port's berth / anchorage polygons (distance from the port where a port has
no polygons). For each completed call the detector compares the AIS draft reported
around arrival with the draft reported up to 12 hours after departure: deeper means
the tanker loaded, shallower that it discharged. Many crews report the new draft later,
so calls without a change are looked at again for 5 days (`app/services/late_call_drafts.py`).

Every call is stored in `port_calls`, so calls seen and cargo measured can be counted
apart; calls that moved cargo also get a `cargo_events` row whose `created_at` is the
departure time, as the rest of the app reads `created_at` as the event time.
On its first run the detector rebuilds calls from the whole state history.
"""

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, or_, select, text

from app.config import settings
from app.database import async_session
from app.models import CargoEvent, PortCall, STSEvent, Vessel, VesselStateHistory
from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder
from app.services.port_call_changes import replace_calls
from app.services.state_intervals import load_state_intervals
from app.services.vessel_cargo import is_gas_carrier
from app.utils.cargo import estimate_cargo_moved, estimate_laden_barrels_from_dwt, is_draft_physically_valid
from app.utils.port_calls import (
    BERTHED_STATE,
    DEPARTURE_SETTLE,
    IN_PORT_STATES,
    LATE_DRAFT,
    LATE_MIN_CHANGE_M,
    LATE_MIN_SHARE_OF_CAPACITY,
    LOADING,
    UNLOADING,
    CallDrafts,
    PortCall as CallWindow,
    classify_call_cargo,
    group_port_calls,
    pick_departure_draft,
)

logger = logging.getLogger(__name__)

RUN_INTERVAL_SECONDS = 10 * 60
# More than MAX_SILENT_STAY, so that a call that waited for a silent ship is still recorded
LIVE_LOOKBACK = timedelta(days=6)
REBUILD_LOOKBACK = timedelta(days=60)
# Intervals this far before the window are read so a long call's arrival is found.
CALL_CONTEXT = timedelta(days=21)
MMSI_CHUNK = 300

# Where to read the draft "in" and "out" of a call
DRAFT_IN_BEFORE = timedelta(hours=72)  # latest draft from 72h before arrival ...
DRAFT_IN_AFTER = timedelta(hours=2)    # ... up to 2h after it, but not the draft she leaves with
DRAFT_OUT_BEFORE = timedelta(hours=2)  # latest draft from 2h before departure ...
DRAFT_OUT_AFTER = timedelta(hours=12)  # ... up to 12h after it
# One writer of port calls at a time: the live detector, the one-time correction and the late drafts
PORT_CALLS_LOCK = asyncio.Lock()
# An event from the old distance-based detector this close to a call is the same call.
LEGACY_MATCH = timedelta(hours=12)

_DRAFTS_SQL = text("""
    SELECT c.idx,
        (SELECT p.draft FROM vessel_positions p
          WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time BETWEEN c.in_lo AND c.in_hi
          ORDER BY p.time DESC LIMIT 1) AS draft_in,
        (SELECT p.draft FROM vessel_positions p
          WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time BETWEEN c.out_lo AND c.out_hi
          ORDER BY p.time DESC LIMIT 1) AS draft_out,
        (SELECT p.draft FROM vessel_positions p
          WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time > c.in_hi AND p.time < c.out_lo
          ORDER BY p.time DESC LIMIT 1) AS at_berth,
        (SELECT array_agg(d.draft ORDER BY d.first) FROM (
            SELECT p.draft, min(p.time) AS first FROM vessel_positions p
            WHERE p.mmsi = c.mmsi AND p.draft IS NOT NULL AND p.time > c.out_hi AND p.time < c.late_hi
            GROUP BY p.draft) d) AS late
    FROM unnest(
        CAST(:idx AS int[]), CAST(:mmsi AS bigint[]),
        CAST(:in_lo AS timestamptz[]), CAST(:in_hi AS timestamptz[]),
        CAST(:out_lo AS timestamptz[]), CAST(:out_hi AS timestamptz[]), CAST(:late_hi AS timestamptz[])
    ) AS c(idx, mmsi, in_lo, in_hi, out_lo, out_hi, late_hi)
""")


def _draft_in_until(call: CallWindow) -> datetime:
    """A stay heard only for a short time ends within the hours after arrival, and the draft then is the new one."""
    return min(call.arrival_time + DRAFT_IN_AFTER, max(call.arrival_time, call.departure_time - DRAFT_OUT_BEFORE))


def _is_past_day(call: CallWindow) -> bool:
    return call.departure_time.date() < (datetime.now(timezone.utc) - timedelta(days=1)).date()


def cargo_moved(ship: Vessel, draft_before: float, draft_after: float) -> Optional[float]:
    """Barrels one ship loaded or discharged; None when her size is unknown."""
    return estimate_cargo_moved(
        draft_before, draft_after, own_empty_draft=ship.own_empty_draft, own_full_draft=ship.own_full_draft,
        length_m=ship.length, beam_m=ship.beam, dwt=ship.dwt, is_gas_carrier=is_gas_carrier(ship),
    )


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

    async def detect(self, since: Optional[datetime] = None, correcting: bool = False) -> dict[str, int]:
        """Record calls that departed since `since` (default: 6 days, or 60 on the first run).

        A stored call that is now part of a longer one is replaced. ``correcting``: the one-time correction, which
        also reads the drafts of stored short calls again, and adds no call where none is stored.
        """
        async with PORT_CALLS_LOCK:
            stats = await self._detect(since, correcting)
        # The daily snapshots count only yesterday and today again, and a call recorded late can be older
        if stats.get("past_days"):
            await GlobalOilFeatureBuilder().recompute_cargo_history()
        return stats

    async def _detect(self, since: Optional[datetime], correcting: bool) -> dict[str, int]:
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
                await self._detect_chunk(session, list(mmsis[i : i + MMSI_CHUNK]), since, now, stats, correcting)
                await session.commit()

        logger.info(
            f"Cargo scan in {time.time() - started:.1f}s since {since:%Y-%m-%d %H:%M}: "
            f"{stats['calls']} new port calls ({stats['loading']} loading, {stats['unloading']} unloading, "
            f"{stats['no_change']} no draft change, {stats['no_draft']} no draft, {stats['legacy']} matched old events, "
            f"{stats['replaced']} stored calls replaced)"
        )
        return dict(stats)

    async def _detect_chunk(
        self, session, mmsis: list[int], since: datetime, now: datetime, stats, correcting: bool
    ) -> None:
        intervals = await load_state_intervals(session, mmsis, since - CALL_CONTEXT)
        known = await self._known_calls(session, mmsis, since)

        new_calls: list[tuple[int, CallWindow]] = []
        replaced: dict[int, list[PortCall]] = {}  # By index in new_calls
        for mmsi, ivs in intervals.items():
            for call in group_port_calls(ivs, now):
                if call.departure_time < since:
                    continue
                stored = [
                    row for row in known.get((mmsi, call.port_id), ())
                    if row.arrival_time <= call.departure_time and row.departure_time >= call.arrival_time
                ]
                if stored:
                    # A stay longer than what was read starts, as far as we know, when its stored row does
                    arrival = min(call.arrival_time, *(row.arrival_time for row in stored))
                    berth_start = min(call.berth_start, *(row.berth_start for row in stored))
                    call = replace(call, arrival_time=arrival, berth_start=berth_start)
                    grown = len(stored) > 1 or stored[0].departure_time < call.departure_time
                    short = _draft_in_until(call) < call.arrival_time + DRAFT_IN_AFTER
                    if not (grown or (correcting and short)):
                        continue
                    replaced[len(new_calls)] = stored
                elif correcting:
                    continue
                new_calls.append((mmsi, call))
        if not new_calls:
            return

        vessels = {
            v.mmsi: v
            for v in (await session.execute(select(Vessel).where(Vessel.mmsi.in_({m for m, _ in new_calls})))).scalars()
        }
        drafts = await self._call_drafts(session, new_calls, vessels)
        legacy = await self._legacy_events(session, mmsis, since)

        for idx, (mmsi, call) in enumerate(new_calls):
            vessel = vessels.get(mmsi)
            draft_in, draft_out = drafts.get(idx, (None, None))
            outcome = classify_call_cargo(draft_in, draft_out, settings.DRAFT_CHANGE_THRESHOLD_M)
            if idx in replaced:
                event = None
                if outcome in (LOADING, UNLOADING) and vessel is not None:
                    event = self._cargo_event(vessel, call, draft_in, draft_out, outcome)
                unlinked = []
                while event is not None and (match := self._match_legacy(legacy, mmsi, call)) is not None:
                    unlinked.append(match.id)
                if await replace_calls(session, replaced[idx], call, draft_in, draft_out, outcome, event, unlinked):
                    stats["replaced"] += 1
                    stats["past_days"] += _is_past_day(call)
                continue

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
            stats["past_days"] += row.cargo_event_id is not None and _is_past_day(call)
            stats["calls"] += 1
            stats[row.outcome] += 1

    async def _known_calls(self, session, mmsis: list[int], since: datetime) -> dict[tuple, list[PortCall]]:
        """``{(mmsi, port): stored calls}``."""
        rows = await session.execute(
            select(PortCall).where(and_(PortCall.mmsi.in_(mmsis), PortCall.departure_time >= since - CALL_CONTEXT))
        )
        known: dict[tuple, list[PortCall]] = defaultdict(list)
        for row in rows.scalars():
            known[(row.mmsi, row.port_id)].append(row)
        return known

    async def _call_drafts(
        self, session, calls: list[tuple[int, CallWindow]], ships: dict[int, Vessel]
    ) -> dict[int, tuple[Optional[float], Optional[float]]]:
        """`{index in calls: (draft in, draft out)}` in one query. Impossible drafts are left out."""
        late_until = await self._late_drafts_until(session, calls)
        params = {
            "idx": list(range(len(calls))),
            "mmsi": [m for m, _ in calls],
            "in_lo": [c.arrival_time - DRAFT_IN_BEFORE for _, c in calls],
            "in_hi": [_draft_in_until(c) for _, c in calls],
            "out_lo": [c.departure_time - DRAFT_OUT_BEFORE for _, c in calls],
            "out_hi": [c.departure_time + DRAFT_OUT_AFTER for _, c in calls],
            "late_hi": late_until,
        }
        found = {}
        for r in await session.execute(_DRAFTS_SQL, params):
            ship = ships.get(calls[r.idx][0])
            length = getattr(ship, "length", None)

            def valid(draft):
                return draft if is_draft_physically_valid(draft, length) else None

            drafts = CallDrafts(
                valid(r.draft_in), valid(r.draft_out), valid(r.at_berth), tuple(d for d in r.late or () if valid(d))
            )
            out = pick_departure_draft(
                drafts, settings.DRAFT_CHANGE_THRESHOLD_M, lambda before, after: self._is_surely_cargo(ship, before, after)
            )
            found[r.idx] = (drafts.before, out)
        return found

    @staticmethod
    async def _late_drafts_until(session, calls: list[tuple[int, CallWindow]]) -> list[datetime]:
        """Per call, when a late draft may no longer belong to it: the ship's next berth or meeting with another ship."""
        mmsis = list({mmsi for mmsi, _ in calls})
        first = min(call.departure_time for _, call in calls)
        last = max(call.departure_time for _, call in calls) + LATE_DRAFT
        berths = await session.execute(
            select(VesselStateHistory.mmsi, VesselStateHistory.started_at).where(
                VesselStateHistory.mmsi.in_(mmsis), VesselStateHistory.state == BERTHED_STATE,
                VesselStateHistory.started_at > first, VesselStateHistory.started_at < last,
            )
        )
        meetings = await session.execute(
            select(STSEvent.vessel_a_mmsi, STSEvent.vessel_b_mmsi, STSEvent.start_time).where(
                or_(STSEvent.vessel_a_mmsi.in_(mmsis), STSEvent.vessel_b_mmsi.in_(mmsis)),
                STSEvent.start_time > first, STSEvent.start_time < last, STSEvent.status != "dismissed",
            )
        )
        stops: dict[int, list[datetime]] = defaultdict(list)
        for mmsi, started in berths:
            stops[mmsi].append(started)
        for ship, other, started in meetings:
            stops[ship].append(started)
            stops[other].append(started)
        return [
            min([call.departure_time + LATE_DRAFT, *(t for t in stops[mmsi] if t > call.departure_time)])
            for mmsi, call in calls
        ]

    @staticmethod
    def _is_surely_cargo(ship: Optional[Vessel], before: float, after: float) -> bool:
        """Whether a change seen late is a cargo, and not ballast or a correction."""
        capacity = ship and estimate_laden_barrels_from_dwt(ship.dwt, length_m=ship.length, beam_m=ship.beam)
        if not capacity or abs(after - before) < LATE_MIN_CHANGE_M:
            return False
        return (cargo_moved(ship, before, after) or 0) >= LATE_MIN_SHARE_OF_CAPACITY * capacity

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
        return CargoEvent(
            mmsi=vessel.mmsi,
            port_id=call.port_id,
            event_type=outcome,
            arrival_time=call.arrival_time,
            departure_time=call.departure_time,
            draft_arrival=draft_in,
            draft_departure=draft_out,
            draft_change=change,
            estimated_volume_barrels=cargo_moved(vessel, draft_in, draft_out),
            confidence=0.8 if abs(change) > 1.0 else 0.5,
            created_at=call.departure_time,
        )
