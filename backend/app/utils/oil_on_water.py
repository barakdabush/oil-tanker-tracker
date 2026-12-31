"""Global oil on water: barrels aboard the world tanker fleet right now, as a range.

Built only from our own AIS. Per ship:

1. **Observation.** ``live`` (heard within LIVE_MAX_AGE_H), ``out_of_range`` or ``dark``
   (silent; carried forward while its voyage could still be running), or ``expired``
   (silent too long; not counted).
2. **Cargo.** Laden: draft-based barrels, or full capacity without a draft. Ballast: zero.
   Unknown with a draft: the draft estimate, wide. Unknown without a draft: the laden share
   of same-size ships we can read, times capacity.

The total is also split by what each ship does (``by_state``), with the states of
``vessel_state_classifier.py``. A silent ship's state is not known, so it goes under
``out_of_range`` or ``dark``. The parts add up to the total.

A ship that changed its MMSI is counted once, under the MMSI heard last.

Total = sum of per-ship means. Range = 2 x quadrature sum of per-ship sigmas (random,
cancels over many ships) plus two systematic terms that do not cancel: carried-forward
ships may have loaded or discharged while silent, and the laden share assumed for
no-draft ships may be off.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional

from app.utils.cargo import (
    CARGO_CALCULATION,
    FILL_BASIS_REL_ERROR,
    LADEN_IN_DOUBT,
    classify_tanker_hull,
    estimate_cargo_on_board,
    estimate_laden_barrels_from_dwt,
)
from app.utils.port_zones import SHOWN_SHIPS_RULE

LIVE_MAX_AGE_H = 6.0
MAX_CARRY_DAYS = 30.0          # longest plausible laden voyage without a usable ETA
ETA_GRACE_H = 48.0             # keep carrying a ship this long past its reported ETA
MAX_ETA_AHEAD_DAYS = 60.0      # ETAs further out than this are not trusted
OCEAN_MIN_LENGTH_M = 120.0
OCEAN_MIN_DWT = 10_000.0

LADEN_FILL = 0.95              # typical fill of a laden tanker, for no-draft priors
DEFAULT_LADEN_SHARE = 0.5      # tankers sail back empty: about half are laden at any time
MIN_PRIOR_SAMPLE = 30          # ships with a known status needed to trust a class's share
CARRIED_SYSTEMATIC = 0.20      # +/- share of carried-forward barrels
PRIOR_SHARE_SYSTEMATIC = 0.10  # +/- laden-share points for no-draft ships
UNKNOWN_DRAFT_SIGMA_OF_CAP = 0.20  # sigma for an ambiguous (deadband) draft, as share of capacity
Z = 2.0                        # ~95% band for the random part

SILENT_STATES = ("out_of_range", "dark")
STATE_NOT_KNOWN = "unknown"    # just heard, but not classified again yet


@dataclass(frozen=True)
class FleetVessel:
    mmsi: int
    length_m: Optional[float]
    beam_m: Optional[float]
    dwt: Optional[float]
    draft_m: Optional[float]
    own_empty_draft: Optional[float]
    own_full_draft: Optional[float]
    cargo_status: Optional[str]       # laden | ballast | unknown | None
    operational_state: Optional[str]
    age_hours: float                  # since last AIS position
    gap_status: Optional[str] = None  # open AIS gap: dark | extended_dark | out_of_coverage
    eta_hours_ahead: Optional[float] = None  # reported ETA minus now (negative = passed)
    superseded: bool = False  # the ship was heard later under another MMSI, which is counted instead


@dataclass(frozen=True)
class ShipCargo:
    observation: str      # live | out_of_range | dark | expired | excluded
    state: str            # its operational state; out_of_range | dark when silent; unknown
    basis: str            # vessel_history | class_drafts | full_load | laden_in_doubt | ballast | ambiguous_draft | prior
    barrels: float
    sigma: float
    capacity: float


@dataclass
class OilOnWaterEstimate:
    total_bbl: float = 0.0
    low_bbl: float = 0.0
    high_bbl: float = 0.0
    ships_counted: int = 0
    ships_live: int = 0
    ships_carried: int = 0
    ships_expired: int = 0
    ships_laden: int = 0
    ships_ballast: int = 0
    ships_unknown: int = 0
    random_sigma_bbl: float = 0.0
    systematic_bbl: float = 0.0
    by_state: dict[str, dict[str, float]] = field(default_factory=dict)  # state -> ships, bbl
    by_basis: dict[str, dict[str, float]] = field(default_factory=dict)
    by_class: dict[str, dict[str, float]] = field(default_factory=dict)  # hull class -> ships, bbl
    laden_share_by_class: dict[str, float] = field(default_factory=dict)
    # Not part of the total: what the ships unheard for 30+ days would add if they looked
    # like the tracked ships of the same size class. An assumption, shown separately.
    untracked_extrapolated_bbl: float = 0.0
    # Left out of everything above: old records of ships that count under a newer MMSI.
    ships_superseded: int = 0
    superseded_bbl: float = 0.0

    def as_dict(self) -> dict:
        return {
            "cargo_calculation": CARGO_CALCULATION,
            "shown_ships_rule": SHOWN_SHIPS_RULE,
            "total_bbl": round(self.total_bbl),
            "low_bbl": round(self.low_bbl),
            "high_bbl": round(self.high_bbl),
            "ships_counted": self.ships_counted,
            "ships_live": self.ships_live,
            "ships_carried": self.ships_carried,
            "ships_expired": self.ships_expired,
            "ships_laden": self.ships_laden,
            "ships_ballast": self.ships_ballast,
            "ships_unknown": self.ships_unknown,
            "random_sigma_bbl": round(self.random_sigma_bbl),
            "systematic_bbl": round(self.systematic_bbl),
            "by_state": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in self.by_state.items()},
            "by_basis": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in self.by_basis.items()},
            "by_class": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in self.by_class.items()},
            "laden_share_by_class": {k: round(v, 3) for k, v in self.laden_share_by_class.items()},
            "untracked_extrapolated_bbl": round(self.untracked_extrapolated_bbl),
            "ships_superseded": self.ships_superseded,
            "superseded_bbl": round(self.superseded_bbl),
        }


def is_ocean_going(v: FleetVessel) -> bool:
    return (v.length_m or 0) >= OCEAN_MIN_LENGTH_M or (v.dwt or 0) >= OCEAN_MIN_DWT


def observation_of(v: FleetVessel) -> str:
    if v.age_hours <= LIVE_MAX_AGE_H:
        return "live"
    eta_ok = (
        v.eta_hours_ahead is not None
        and -ETA_GRACE_H <= v.eta_hours_ahead <= MAX_ETA_AHEAD_DAYS * 24
    )
    if not eta_ok and v.age_hours > MAX_CARRY_DAYS * 24:
        return "expired"
    if v.eta_hours_ahead is not None and v.eta_hours_ahead < -ETA_GRACE_H and v.age_hours > ETA_GRACE_H:
        return "expired"  # its own ETA has long passed: the voyage is over
    return "dark" if v.gap_status in ("dark", "extended_dark") else "out_of_range"


def state_of(v: FleetVessel, observation: str) -> str:
    if observation != "live":
        return observation
    is_known = v.operational_state and v.operational_state not in SILENT_STATES
    return v.operational_state if is_known else STATE_NOT_KNOWN


def _hull_class(v: FleetVessel) -> str:
    return classify_tanker_hull(v.length_m, v.beam_m) or "Other"


def laden_share_by_class(vessels: Iterable[FleetVessel]) -> dict[str, float]:
    """Share laden among live ocean-going ships whose status is known, per hull class."""
    counts: dict[str, list[int]] = {}
    for v in vessels:
        if v.age_hours > LIVE_MAX_AGE_H or v.cargo_status not in ("laden", "ballast"):
            continue
        c = counts.setdefault(_hull_class(v), [0, 0])
        c[0] += v.cargo_status == "laden"
        c[1] += 1
    all_laden = sum(c[0] for c in counts.values())
    all_known = sum(c[1] for c in counts.values())
    overall = all_laden / all_known if all_known >= MIN_PRIOR_SAMPLE else DEFAULT_LADEN_SHARE
    shares = {"*": overall}
    for cls, (laden, known) in counts.items():
        shares[cls] = laden / known if known >= MIN_PRIOR_SAMPLE else overall
    return shares


def ship_cargo(v: FleetVessel, shares: dict[str, float]) -> Optional[ShipCargo]:
    """Barrels aboard one ship (mean and sigma), or None when it cannot be sized."""
    if not is_ocean_going(v):
        return None
    capacity = estimate_laden_barrels_from_dwt(v.dwt, length_m=v.length_m, beam_m=v.beam_m)
    if capacity is None or capacity <= 0:
        return None
    obs = observation_of(v)
    state = state_of(v, obs)
    if obs == "expired":
        return ShipCargo(obs, state, "expired", 0.0, 0.0, capacity)

    status = v.cargo_status if v.cargo_status in ("laden", "ballast") else "unknown"
    est = estimate_cargo_on_board(
        v.draft_m,
        own_empty_draft=v.own_empty_draft,
        own_full_draft=v.own_full_draft,
        length_m=v.length_m,
        beam_m=v.beam_m,
        dwt=v.dwt,
        assume_laden=status == "laden",
    )
    if status == "ballast":
        return ShipCargo(obs, state, "ballast", 0.0, 0.0, capacity)
    if status == "laden" and est is not None:
        if est.basis == LADEN_IN_DOUBT:
            sigma = UNKNOWN_DRAFT_SIGMA_OF_CAP * capacity
        else:
            sigma = est.barrels * FILL_BASIS_REL_ERROR[est.basis] / Z
        return ShipCargo(obs, state, est.basis, est.barrels, sigma, capacity)
    if est is not None:  # unknown status, draft in the ambiguous middle
        return ShipCargo(obs, state, "ambiguous_draft", est.barrels, UNKNOWN_DRAFT_SIGMA_OF_CAP * capacity, capacity)
    p = shares.get(_hull_class(v), shares.get("*", DEFAULT_LADEN_SHARE))
    full = LADEN_FILL * capacity
    return ShipCargo(obs, state, "prior", p * full, full * math.sqrt(p * (1 - p)), capacity)


def estimate_oil_on_water(vessels: list[FleetVessel]) -> OilOnWaterEstimate:
    shares = laden_share_by_class(v for v in vessels if is_ocean_going(v) and not v.superseded)
    out = OilOnWaterEstimate(laden_share_by_class=shares)
    var = 0.0
    carried_bbl = 0.0
    prior_full_bbl = 0.0
    class_bbl: dict[str, list[float]] = {}  # hull class -> [barrels, ships] among counted ships
    expired_by_class: dict[str, int] = {}
    for v in vessels:
        sc = ship_cargo(v, shares)
        if sc is None:
            continue
        if v.superseded:
            if sc.observation != "expired":
                out.ships_superseded += 1
                out.superseded_bbl += sc.barrels
            continue
        cls = _hull_class(v)
        if sc.observation == "expired":
            out.ships_expired += 1
            expired_by_class[cls] = expired_by_class.get(cls, 0) + 1
            continue
        cb = class_bbl.setdefault(cls, [0.0, 0])
        cb[0] += sc.barrels
        cb[1] += 1
        out.ships_counted += 1
        if sc.observation == "live":
            out.ships_live += 1
        else:
            out.ships_carried += 1
            carried_bbl += sc.barrels
        if sc.basis == "ballast":
            out.ships_ballast += 1
        elif sc.basis in ("ambiguous_draft", "prior"):
            out.ships_unknown += 1
        else:
            out.ships_laden += 1
        if sc.basis == "prior":
            prior_full_bbl += LADEN_FILL * sc.capacity
        out.total_bbl += sc.barrels
        var += sc.sigma**2
        for bucket, key in ((out.by_state, sc.state), (out.by_basis, sc.basis), (out.by_class, cls)):
            b = bucket.setdefault(key, {"ships": 0, "bbl": 0.0})
            b["ships"] += 1
            b["bbl"] += sc.barrels

    for cls, n in expired_by_class.items():
        bbl, ships = class_bbl.get(cls, (0.0, 0))
        if ships:
            out.untracked_extrapolated_bbl += n * bbl / ships
    out.random_sigma_bbl = math.sqrt(var)
    out.systematic_bbl = CARRIED_SYSTEMATIC * carried_bbl + PRIOR_SHARE_SYSTEMATIC * prior_full_bbl
    half_width = Z * out.random_sigma_bbl + out.systematic_bbl
    out.low_bbl = max(0.0, out.total_bbl - half_width)
    out.high_bbl = out.total_bbl + half_width
    return out
