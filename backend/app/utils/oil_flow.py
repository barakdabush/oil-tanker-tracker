"""Barrels moved per day: global seaborne oil flow from our own AIS drafts.

Two numbers, kept apart:

1. **Observed loads and discharges.** For every ocean-going tanker we keep one draft per
   UTC day (the last one reported that day). A jump between two observed days is a load
   (deeper) or a discharge (shallower), sized with the same draft-to-barrels function the
   oil-on-water stock uses, so stock and flow agree. These are real measurements, but only
   of ships we hear before and after, so they are a floor, not the global number.

2. **Estimated global flow (Little's law).** In steady state, barrels loaded per day =
   barrels on water / days a barrel spends aboard. The time aboard comes from ships we hear
   on most days (``well observed``): turnover = their loads / their barrel-days aboard over
   the window. Global flow = turnover x the global oil-on-water stock. Ships seen only near
   ports would inflate turnover (we would see their loads but not their weeks at sea), which
   is why only well-observed ships set it.

Range: turnover is bootstrapped over well-observed ships; flow low = turnover low x stock
low, flow high = turnover high x stock high.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

from app.utils.cargo import estimate_cargo_on_board, estimate_laden_barrels_from_dwt, is_draft_physically_valid

WINDOW_DAYS = 30
MAX_STEP_GAP_DAYS = 3          # a draft jump counts only if the ship was heard this recently before it
CARRY_GAP_DAYS = 3             # short silences are filled with the last draft when counting barrel-days
MIN_STEP_DRAFT_M = 1.0         # smaller draft changes are trim, squat or typing corrections
MIN_STEP_FILL = 0.25           # ... and so are changes under a quarter of capacity
WELL_OBSERVED_MIN_SHARE = 0.4  # heard (with a draft) on at least this share of window days
MIN_WELL_OBSERVED_SHIPS = 30   # fewer than this and turnover is not published
BOOTSTRAP_RUNS = 200
BOOTSTRAP_SEED = 20261220
MIN_TURNOVER_DAYS = 3.0        # a barrel cannot average less than this aboard: guards tiny samples


@dataclass(frozen=True)
class ShipSpec:
    mmsi: int
    length_m: Optional[float]
    beam_m: Optional[float]
    dwt: Optional[float]
    min_draft: Optional[float]
    max_draft: Optional[float]


@dataclass(frozen=True)
class CargoStep:
    mmsi: int
    day: date          # first day the new draft was reported
    kind: str          # load | discharge
    barrels: float     # always positive
    draft_from: float
    draft_to: float
    gap_days: int      # days since the previous observed draft


@dataclass
class Turnover:
    per_day: Optional[float] = None       # share of barrels aboard that is loaded each day
    low: Optional[float] = None
    high: Optional[float] = None
    discharge_per_day: Optional[float] = None
    ships: int = 0
    barrel_days: float = 0.0
    loads_bbl: float = 0.0
    discharges_bbl: float = 0.0

    @property
    def days_aboard(self) -> Optional[float]:
        return 1.0 / self.per_day if self.per_day else None


@dataclass
class DayFlow:
    day: date
    loads_bbl: float = 0.0
    loads: int = 0
    discharges_bbl: float = 0.0
    discharges: int = 0
    ships_observed: int = 0


@dataclass
class FlowEstimate:
    window_start: date
    window_end: date
    turnover: Turnover
    days: list[DayFlow] = field(default_factory=list)
    stock_bbl: Optional[float] = None
    stock_low_bbl: Optional[float] = None
    stock_high_bbl: Optional[float] = None
    flow_bbl_d: Optional[float] = None
    flow_low_bbl_d: Optional[float] = None
    flow_high_bbl_d: Optional[float] = None

    def as_dict(self) -> dict:
        t = self.turnover
        window = [d for d in self.days if self.window_start <= d.day <= self.window_end]
        n = max(1, len(window))
        return {
            "window_start": self.window_start.isoformat(),
            "window_end": self.window_end.isoformat(),
            "flow_bbl_d": _r(self.flow_bbl_d),
            "flow_low_bbl_d": _r(self.flow_low_bbl_d),
            "flow_high_bbl_d": _r(self.flow_high_bbl_d),
            "stock_bbl": _r(self.stock_bbl),
            "stock_low_bbl": _r(self.stock_low_bbl),
            "stock_high_bbl": _r(self.stock_high_bbl),
            "turnover_per_day": _r(t.per_day, 5),
            "turnover_low": _r(t.low, 5),
            "turnover_high": _r(t.high, 5),
            "discharge_turnover_per_day": _r(t.discharge_per_day, 5),
            "days_aboard": _r(t.days_aboard, 1),
            "well_observed_ships": t.ships,
            "observed_loads_bbl_d": round(sum(d.loads_bbl for d in window) / n),
            "observed_discharges_bbl_d": round(sum(d.discharges_bbl for d in window) / n),
            "observed_loads": sum(d.loads for d in window),
            "observed_discharges": sum(d.discharges for d in window),
            "days": [
                {
                    "date": d.day.isoformat(),
                    "loads_bbl": round(d.loads_bbl),
                    "loads": d.loads,
                    "discharges_bbl": round(d.discharges_bbl),
                    "discharges": d.discharges,
                    "ships_observed": d.ships_observed,
                }
                for d in self.days
            ],
        }


def _r(x: Optional[float], nd: int = 0) -> Optional[float]:
    if x is None:
        return None
    return round(x, nd) if nd else round(x)


def capacity_of(spec: ShipSpec) -> Optional[float]:
    return estimate_laden_barrels_from_dwt(spec.dwt, length_m=spec.length_m, beam_m=spec.beam_m)


def barrels_at(spec: ShipSpec, draft: float) -> Optional[float]:
    est = estimate_cargo_on_board(
        draft,
        min_draft=spec.min_draft,
        max_draft=spec.max_draft,
        length_m=spec.length_m,
        beam_m=spec.beam_m,
        dwt=spec.dwt,
    )
    return est.barrels if est else None


def clean_series(spec: ShipSpec, daily: Iterable[tuple[date, Optional[float]]]) -> list[tuple[date, float]]:
    """Sorted (day, draft) pairs with physically valid drafts only."""
    out = [
        (d, float(x))
        for d, x in daily
        if x is not None and is_draft_physically_valid(x, length_m=spec.length_m)
    ]
    out.sort(key=lambda p: p[0])
    return out


def detect_steps(spec: ShipSpec, series: list[tuple[date, float]]) -> list[CargoStep]:
    """Loads and discharges from jumps between consecutive observed daily drafts."""
    cap = capacity_of(spec)
    if not cap or len(series) < 2:
        return []
    steps: list[CargoStep] = []
    prev_day, prev_draft = series[0]
    prev_bbl = barrels_at(spec, prev_draft)
    for day, draft in series[1:]:
        bbl = barrels_at(spec, draft)
        if bbl is not None and prev_bbl is not None:
            delta = bbl - prev_bbl
            if abs(draft - prev_draft) >= MIN_STEP_DRAFT_M and abs(delta) >= MIN_STEP_FILL * cap:
                steps.append(
                    CargoStep(
                        mmsi=spec.mmsi,
                        day=day,
                        kind="load" if delta > 0 else "discharge",
                        barrels=abs(delta),
                        draft_from=prev_draft,
                        draft_to=draft,
                        gap_days=(day - prev_day).days,
                    )
                )
        prev_day, prev_draft, prev_bbl = day, draft, bbl
    return steps


def barrel_days(
    spec: ShipSpec, series: list[tuple[date, float]], start: date, end: date
) -> tuple[float, int]:
    """Barrels aboard summed over window days, filling silences up to CARRY_GAP_DAYS.

    Returns (barrel_days, days_with_a_draft_in_window).
    """
    total = 0.0
    observed_days = 0
    last: Optional[tuple[date, float]] = None
    by_day = {d: x for d, x in series}
    # last observation before the window, to seed short carries into it
    for d, x in series:
        if d < start:
            last = (d, x)
        else:
            break
    day = start
    while day <= end:
        if day in by_day:
            last = (day, by_day[day])
            observed_days += 1
        if last is not None and (day - last[0]).days <= CARRY_GAP_DAYS:
            b = barrels_at(spec, last[1])
            if b is not None:
                total += b
        day += timedelta(days=1)
    return total, observed_days


def estimate_turnover(
    ships: list[tuple[ShipSpec, list[tuple[date, float]], list[CargoStep]]],
    start: date,
    end: date,
) -> Turnover:
    """Share of barrels aboard loaded per day, from ships heard on most window days."""
    n_days = (end - start).days + 1
    rows: list[tuple[float, float, float]] = []  # (barrel_days, loads_bbl, discharges_bbl)
    for spec, series, steps in ships:
        bd, observed = barrel_days(spec, series, start, end)
        if observed < WELL_OBSERVED_MIN_SHARE * n_days or bd <= 0:
            continue
        loads = sum(
            s.barrels for s in steps if s.kind == "load" and start <= s.day <= end and s.gap_days <= MAX_STEP_GAP_DAYS
        )
        discharges = sum(
            s.barrels
            for s in steps
            if s.kind == "discharge" and start <= s.day <= end and s.gap_days <= MAX_STEP_GAP_DAYS
        )
        rows.append((bd, loads, discharges))

    t = Turnover(ships=len(rows))
    if not rows:
        return t
    t.barrel_days = sum(r[0] for r in rows)
    t.loads_bbl = sum(r[1] for r in rows)
    t.discharges_bbl = sum(r[2] for r in rows)
    if len(rows) < MIN_WELL_OBSERVED_SHIPS or t.barrel_days <= 0:
        return t

    cap = 1.0 / MIN_TURNOVER_DAYS
    t.per_day = min(cap, t.loads_bbl / t.barrel_days)
    t.discharge_per_day = min(cap, t.discharges_bbl / t.barrel_days)

    rng = random.Random(BOOTSTRAP_SEED)
    samples: list[float] = []
    for _ in range(BOOTSTRAP_RUNS):
        bd = ld = 0.0
        for _ in range(len(rows)):
            r = rows[rng.randrange(len(rows))]
            bd += r[0]
            ld += r[1]
        if bd > 0:
            samples.append(min(cap, ld / bd))
    samples.sort()
    if samples:
        t.low = samples[int(0.025 * (len(samples) - 1))]
        t.high = samples[int(0.975 * (len(samples) - 1))]
    return t


def daily_flows(
    ships: list[tuple[ShipSpec, list[tuple[date, float]], list[CargoStep]]], start: date, end: date
) -> list[DayFlow]:
    days = {}
    d = start
    while d <= end:
        days[d] = DayFlow(day=d)
        d += timedelta(days=1)
    for _, series, steps in ships:
        for day, _draft in series:
            if day in days:
                days[day].ships_observed += 1
        for s in steps:
            if s.day not in days or s.gap_days > MAX_STEP_GAP_DAYS:
                continue
            if s.kind == "load":
                days[s.day].loads += 1
                days[s.day].loads_bbl += s.barrels
            else:
                days[s.day].discharges += 1
                days[s.day].discharges_bbl += s.barrels
    return list(days.values())


def estimate_flow(
    fleet: list[tuple[ShipSpec, Iterable[tuple[date, Optional[float]]]]],
    *,
    window_end: date,
    series_start: date,
    stock_bbl: Optional[float] = None,
    stock_low_bbl: Optional[float] = None,
    stock_high_bbl: Optional[float] = None,
    window_days: int = WINDOW_DAYS,
) -> FlowEstimate:
    """Observed daily loads/discharges from ``series_start`` to ``window_end``, turnover over
    the last ``window_days`` completed days, and global flow = turnover x stock."""
    window_start = window_end - timedelta(days=window_days - 1)
    prepared = []
    for spec, daily in fleet:
        series = clean_series(spec, daily)
        prepared.append((spec, series, detect_steps(spec, series)))

    est = FlowEstimate(
        window_start=window_start,
        window_end=window_end,
        turnover=estimate_turnover(prepared, window_start, window_end),
        days=daily_flows(prepared, series_start, window_end),
        stock_bbl=stock_bbl,
        stock_low_bbl=stock_low_bbl,
        stock_high_bbl=stock_high_bbl,
    )
    t = est.turnover
    if t.per_day is not None and stock_bbl:
        est.flow_bbl_d = t.per_day * stock_bbl
        est.flow_low_bbl_d = (t.low or t.per_day) * (stock_low_bbl or stock_bbl)
        est.flow_high_bbl_d = (t.high or t.per_day) * (stock_high_bbl or stock_bbl)
    return est
