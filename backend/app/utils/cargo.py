"""Cargo volume, hull-class DWT estimation, and physical draft validation utilities."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from app.config import settings
from app.utils.mmsi_mid import is_plausible_tanker_aspect_ratio

# ITU-R M.1371-5 AIS Message 5 encodes 255 (25.5 m) as "not available / >=25.5m" sentinel
AIS_DRAFT_SENTINEL_M = 25.4

# (hull length below, factor): median registered / length-x-beam deadweight, live fleet 2026-12-24
_HULL_DWT_CORRECTION = ((120.0, 0.72), (170.0, 0.78), (230.0, 0.98), (300.0, 0.94), (float("inf"), 1.0))


def classify_tanker_hull(length_m: Optional[float], beam_m: Optional[float] = None) -> Optional[str]:
    """Classify an oil/product tanker into its standard maritime size class from hull length."""
    eff_len = _effective_hull_length(length_m, beam_m)
    if eff_len is None or eff_len < 60.0:
        return None
    if eff_len >= 350.0:
        return "ULCC"
    if eff_len >= 300.0:
        return "VLCC"
    if eff_len >= 260.0:
        return "Suezmax"
    if eff_len >= 230.0:
        return "Aframax"
    if eff_len >= 210.0:
        return "LR1"
    if eff_len >= 170.0:
        return "MR"
    if eff_len >= 120.0:
        return "Handysize"
    return "Coastal"


def _effective_hull_length(length_m: Optional[float], beam_m: Optional[float] = None) -> Optional[float]:
    """Return effective hull length (meters), handling swapped AIS length/beam values."""
    l_val = float(length_m) if (length_m is not None and math.isfinite(float(length_m)) and float(length_m) > 0) else None
    b_val = float(beam_m) if (beam_m is not None and math.isfinite(float(beam_m)) and float(beam_m) > 0) else None
    if l_val is None and b_val is None:
        return None
    if l_val is not None and b_val is not None:
        return max(l_val, b_val)
    return l_val if l_val is not None else b_val


def estimate_dwt_from_dimensions(
    length_m: Optional[float],
    beam_m: Optional[float] = None,
) -> Optional[float]:
    """Estimate commercial oil tanker DWT (metric tonnes) from AIS length × beam.

    The scaling law `DWT ≈ 0.045 * L^2 * B` runs high on smaller tankers, so it is corrected per
    length band against 1,333 oil tankers with a registered deadweight. Still a guess (typically
    5-12% off): use it inside totals and rules, never as a ship's own figure (`sourced_dwt`).
    """
    l_val = float(length_m) if (length_m is not None and math.isfinite(float(length_m)) and float(length_m) > 0) else None
    b_val = float(beam_m) if (beam_m is not None and math.isfinite(float(beam_m)) and float(beam_m) > 0) else None
    if l_val is None:
        return None

    # Handle swapped AIS length/beam
    if b_val is not None and b_val > l_val:
        l_val, b_val = b_val, l_val

    if l_val < 60.0 or l_val > 460.0:
        return None

    # Reject corrupted tiny beam (e.g., 1.0m AIS glitch) and fall back to standard L/6 ratio
    if b_val is None or b_val < 8.0 or b_val > 80.0:
        b_val = l_val / 6.0

    correction = next(factor for limit, factor in _HULL_DWT_CORRECTION if l_val < limit)
    est = 0.045 * (l_val ** 2) * b_val * correction
    est = max(500.0, min(450_000.0, est))
    return float(round(est, -2))


# A deadweight this many times larger or smaller than a hull of its size can carry describes another
# ship: one with the same name, a wrong IMO, or a pusher tug whose AIS length includes its barge.
MAX_HULL_MISMATCH = 3.5
_SMALLEST_ESTIMATED_LENGTH_M = 60.0


def contradicts_hull(dwt: Optional[float], length_m: Optional[float], beam_m: Optional[float] = None) -> bool:
    """True when a hull of this size cannot have this deadweight. False when the length is unknown."""
    if not length_m or length_m <= 0:
        return False  # A beam alone must not be read as a length
    length = _effective_hull_length(length_m, beam_m)
    if beam_m and not is_plausible_tanker_aspect_ratio(max(length_m, beam_m), min(length_m, beam_m)):
        beam_m = None  # A typing error in the beam says nothing about the deadweight
        length_m = length
    if not dwt or dwt <= 0 or length is None:
        return False
    if length < _SMALLEST_ESTIMATED_LENGTH_M:  # Too small for an estimate, so only too much can be told
        most = estimate_dwt_from_dimensions(_SMALLEST_ESTIMATED_LENGTH_M)
        return dwt > MAX_HULL_MISMATCH * (most or 0)
    hull_dwt = estimate_dwt_from_dimensions(length_m, beam_m)
    return hull_dwt is not None and max(dwt, hull_dwt) / min(dwt, hull_dwt) > MAX_HULL_MISMATCH


def is_another_ships_dwt(
    dwt: Optional[float], dwt_source: Optional[str], length_m: Optional[float], beam_m: Optional[float]
) -> bool:
    """Whether a stored deadweight must go. One found by IMO number in a register stays: there the AIS size is wrong."""
    return dwt_source not in _DWT_SOURCES_BY_IMO and contradicts_hull(dwt, length_m, beam_m)


# (hull length from, lowest draft, highest draft), in metres
_DRAFT_BOUNDS = (
    (300.0, 7.5, 23.5), (260.0, 6.0, 19.5), (230.0, 5.0, 17.5), (170.0, 4.0, 16.0), (120.0, 2.5, 13.5), (0.0, 1.0, 10.0),
)
_DRAFT_BOUNDS_UNKNOWN_LENGTH = (1.0, 25.3)


def get_physical_draft_bounds(length_m: Optional[float]) -> tuple[float, float]:
    """Return `(min_draft_m, max_draft_m)` physical limits for a tanker of given hull length.

    Rejects physically impossible drafts such as 10x-divided VLCC drafts (1.91m, 2.05m)
    and the ITU-R M.1371-5 25.5m sentinel.
    """
    if length_m is None or not math.isfinite(float(length_m)) or float(length_m) <= 0:
        return _DRAFT_BOUNDS_UNKNOWN_LENGTH
    return next((low, high) for length_from, low, high in _DRAFT_BOUNDS if float(length_m) >= length_from)


def draft_is_valid_sql(draft: str, length: str) -> str:
    """`is_draft_physically_valid` as SQL."""
    cases = " ".join(f"WHEN {length} >= {start} THEN {draft} BETWEEN {low} AND {high}" for start, low, high in _DRAFT_BOUNDS)
    low, high = _DRAFT_BOUNDS_UNKNOWN_LENGTH
    return f"(CASE WHEN COALESCE({length}, 0) <= 0 THEN {draft} BETWEEN {low} AND {high} {cases} END)"


def is_draft_physically_valid(
    draft_m: Optional[float],
    length_m: Optional[float] = None,
) -> bool:
    """Return True iff `draft_m` is finite, below the 25.5m AIS sentinel, and within hull bounds."""
    if draft_m is None or isinstance(draft_m, bool):
        return False
    try:
        val = float(draft_m)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(val) or val <= 0.0 or val >= AIS_DRAFT_SENTINEL_M:
        return False
    lo, hi = get_physical_draft_bounds(length_m)
    return lo <= val <= hi


def get_class_laden_ballast_thresholds(length_m: Optional[float]) -> Optional[tuple[float, float]]:
    """Return `(ballast_max_m, laden_min_m)` draft cutoffs for a tanker hull length.

    Includes an intentional neutral deadband between ballast and laden thresholds
    so part-cargo / ambiguous drafts remain `unknown` unless per-vessel history resolves them.
    """
    if length_m is None or not math.isfinite(float(length_m)) or float(length_m) < 60.0:
        return None
    l_val = float(length_m)
    if l_val >= 300.0:
        return (13.0, 15.5)  # VLCC
    if l_val >= 260.0:
        return (11.0, 13.0)  # Suezmax
    if l_val >= 230.0:
        return (10.0, 12.0)  # Aframax / LR2
    if l_val >= 210.0:
        return (9.5, 11.2)   # LR1 / Panamax
    if l_val >= 170.0:
        return (8.8, 10.2)   # MR
    if l_val >= 120.0:
        return (6.2, 7.6)    # Handysize
    return (4.0, 5.5)        # Coastal


SEAWATER_DENSITY_T_PER_M3 = 1.025
CRUDE_DENSITY_T_PER_M3 = 0.86     # medium crude, ~33 API
PRODUCT_DENSITY_T_PER_M3 = 0.80   # blended clean/dirty products
BARRELS_PER_M3 = 6.2898
# Barrels in one metric tonne of crude (~7.31); used to convert tonne-based statistics.
CRUDE_BARRELS_PER_TONNE = BARRELS_PER_M3 / CRUDE_DENSITY_T_PER_M3
# Hulls this long or longer mostly carry crude; shorter ones mostly carry products.
CRUDE_CARRIER_MIN_LENGTH_M = 230.0
# Crude payload factor: 90% of DWT is cargo (the rest is fuel, water, stores) × 7.31 bbl/t
# ≈ 6.6 bbl per tonne of DWT. Also used in SQL aggregates.
LADEN_BARRELS_PER_DWT = 6.6


def cargo_density_for_hull(length_m: Optional[float]) -> float:
    """Return the assumed cargo density (t/m³): crude for Aframax and larger, products below."""
    eff_len = _effective_hull_length(length_m)
    if eff_len is not None and eff_len >= CRUDE_CARRIER_MIN_LENGTH_M:
        return CRUDE_DENSITY_T_PER_M3
    return PRODUCT_DENSITY_T_PER_M3


def estimate_cargo_volume(length: float, beam: float, draft_change: float) -> float:
    """Estimate barrels loaded or discharged from a change in draft.

    The hull sinks by ``draft_change`` and pushes aside a volume of seawater
    ``L × B × Δdraft × C`` whose weight equals the cargo's weight. Oil is lighter
    than seawater, so the same weight fills more barrels:
    ``barrels = seawater_m³ × (1.025 / cargo_density) × 6.29``.
    """
    if not length or not beam or not draft_change:
        return 0.0

    seawater_m3 = abs(length) * abs(beam) * abs(draft_change) * settings.BLOCK_COEFFICIENT
    cargo_tonnes = seawater_m3 * SEAWATER_DENSITY_T_PER_M3
    cargo_m3 = cargo_tonnes / cargo_density_for_hull(max(abs(length), abs(beam)))
    return round(cargo_m3 * BARRELS_PER_M3, 0)


def estimate_laden_barrels_from_dwt(
    dwt: Optional[float],
    length_m: Optional[float] = None,
    beam_m: Optional[float] = None,
) -> Optional[float]:
    """Estimate barrels carried by a laden tanker from DWT (or hull length × beam fallback)."""
    eff_dwt: Optional[float] = None
    if dwt is not None and not isinstance(dwt, bool):
        try:
            val = float(dwt)
            if math.isfinite(val) and val > 0:
                eff_dwt = val
        except (TypeError, ValueError):
            eff_dwt = None
    if eff_dwt is None:
        eff_dwt = estimate_dwt_from_dimensions(length_m, beam_m)
    if eff_dwt is None or eff_dwt <= 0:
        return None
    return round(eff_dwt * LADEN_BARRELS_PER_DWT, 0)




# Typical empty draft (m) per hull class.
CLASS_EMPTY_DRAFT_M: dict[str, float] = {
    "ULCC": 11.0, "VLCC": 10.0, "Suezmax": 8.0, "Aframax": 7.0, "LR1": 6.5, "MR": 6.0, "Handysize": 5.0, "Coastal": 3.0,
}
# (hull length below, full draft in m): median registered maximum draught of 689 tankers whose
# draught, size and deadweight agree. The register has no ship of 350 m, so that value is typical.
_FULL_DRAFT_BY_LENGTH = (
    (80.0, 5.0), (100.0, 5.7), (120.0, 6.7), (135.0, 8.0), (150.0, 8.9), (170.0, 9.8), (190.0, 11.7),
    (210.0, 12.5), (230.0, 14.2), (260.0, 14.9), (300.0, 16.5), (350.0, 22.5), (float("inf"), 24.0),
)
# A "full" draft outside this range of the typical one cannot belong to a ship of that length
_FULL_SHARE_LIMITS = (0.70, 1.25)
# An own lightest draft below this share of the typical empty one is more likely a typing error.
_OWN_EMPTY_MIN_SHARE = 0.6
# The empty and full drafts must be at least this far apart (m).
MIN_DRAFT_SPAN_M = 2.0
# Relative ± error of a single-ship estimate, by what it was based on.
FILL_BASIS_REL_ERROR = {
    "vessel_history": 0.15,  # this ship's own empty and full drafts
    "mixed": 0.20,           # one of the two is its own, the other is typical for its size
    "class_drafts": 0.25,    # typical drafts for its size
    "full_load": 0.35,       # no usable draft: assumed full because it is laden
}
# The status says laden, but the ship sits about as high as an empty one. The range goes down to 0.
LADEN_IN_DOUBT = "laden_in_doubt"
_DOUBT_BELOW = 0.4  # of the way from the empty to the full draft
# Stored with each estimate, so that charts can show the day the calculation changed.
# 2: a loaded ship is weighed against its own full draft. 3: deadweights borrowed from sister ships.
# Older estimates have no number.
CARGO_CALCULATION = 3


@dataclass(frozen=True)
class CargoEstimate:
    """Barrels on board one tanker, with a ± range and what the estimate rests on."""

    barrels: float
    low: float
    high: float
    fill_fraction: float
    basis: str  # key of FILL_BASIS_REL_ERROR, or LADEN_IN_DOUBT


@dataclass(frozen=True)
class DraftRange:
    """How deep a ship sits empty and full, and which of the two are its own."""

    empty: float
    full: float
    own_empty: bool
    own_full: bool

    @property
    def basis(self) -> str:
        if self.own_empty and self.own_full:
            return "vessel_history"
        return "mixed" if self.own_empty or self.own_full else "class_drafts"


def typical_full_draft(length_m: Optional[float], beam_m: Optional[float] = None) -> Optional[float]:
    """The usual maximum draught of a tanker this long; None when its size is unknown."""
    length = _effective_hull_length(length_m, beam_m)
    if length is None or length < 60.0:
        return None
    return next(full for limit, full in _FULL_DRAFT_BY_LENGTH if length < limit)


def draft_range(
    own_empty_draft: Optional[float],
    own_full_draft: Optional[float],
    length_m: Optional[float],
    beam_m: Optional[float] = None,
) -> Optional[DraftRange]:
    """The drafts of an empty and a full hull; None when its size is unknown.

    ``own_empty_draft`` and ``own_full_draft`` are the ship's own (app/services/draft_history.py, which also drops
    a deepest draft that is not a full one). An own lightest draft counts only if the ship was then
    really light. For a side without an own value, the typical one stands in.
    """
    hull_class = classify_tanker_hull(length_m, beam_m)
    length = _effective_hull_length(length_m, beam_m)
    thresholds = get_class_laden_ballast_thresholds(length)
    typical_full = typical_full_draft(length_m, beam_m)
    if hull_class is None or typical_full is None or thresholds is None:
        return None
    typical_empty = CLASS_EMPTY_DRAFT_M[hull_class]
    shallowest, deepest = (share * typical_full for share in _FULL_SHARE_LIMITS)
    own_empty = own_empty_draft is not None and _OWN_EMPTY_MIN_SHARE * typical_empty <= own_empty_draft <= thresholds[0]
    own_full = own_full_draft is not None and shallowest <= own_full_draft <= deepest
    found = DraftRange(
        own_empty_draft if own_empty else typical_empty, own_full_draft if own_full else typical_full, own_empty, own_full
    )
    if found.full - found.empty < MIN_DRAFT_SPAN_M:
        return DraftRange(typical_empty, typical_full, False, False)
    return found


# Deadweight / (1.025 x length x beam x draught) of a tanker at her registered maximum draught. Above
# it she could not float with that much on board, so the draught was read while she was not full.
_FULL_LOAD_COEFFICIENT = (0.45, 0.80)


def fits_full_load(draught_m: float, dwt: float, length_m: Optional[float], beam_m: Optional[float]) -> bool:
    """Whether a registered draught can be the one at which the ship carries her whole deadweight."""
    if not length_m or not beam_m or not is_draft_physically_valid(draught_m, max(length_m, beam_m)):
        return False
    low, high = _FULL_LOAD_COEFFICIENT
    return low <= dwt / (SEAWATER_DENSITY_T_PER_M3 * length_m * beam_m * draught_m) <= high


# Waterplane area of a tanker / (length x beam): each metre less draft is this much less weight on board
_WATERPLANE_COEFFICIENT = 0.9
_USUAL_FULL_LOAD_COEFFICIENT = 0.64
_CARGO_SHARE_OF_DWT = LADEN_BARRELS_PER_DWT / CRUDE_BARRELS_PER_TONNE


def _loaded_fill(
    draft_m: float, full_draft_m: float, dwt: Optional[float], length_m: Optional[float], beam_m: Optional[float]
) -> float:
    """Share of a full cargo on a loaded ship that floats higher than at her full draft.

    Not the way from the empty to the full draft: an empty ship sits as deep as she does because of
    ballast water, so a loaded one at that draft still carries a good part of a cargo.
    """
    low, high = _FULL_LOAD_COEFFICIENT
    coefficient = _USUAL_FULL_LOAD_COEFFICIENT
    if dwt and length_m and beam_m:
        found = dwt / (SEAWATER_DENSITY_T_PER_M3 * length_m * beam_m * full_draft_m)
        coefficient = found if low <= found <= high else coefficient
    lost_share_of_dwt = (1 - draft_m / full_draft_m) * _WATERPLANE_COEFFICIENT / coefficient
    return 1 - lost_share_of_dwt / _CARGO_SHARE_OF_DWT


def estimate_cargo_on_board(
    draft_m: Optional[float],
    *,
    own_empty_draft: Optional[float],
    own_full_draft: Optional[float],
    length_m: Optional[float],
    beam_m: Optional[float],
    dwt: Optional[float],
    assume_laden: bool = False,
) -> Optional[CargoEstimate]:
    """Estimate barrels on board from how deep the hull sits.

    A ship known to be laden (``assume_laden``) carries a full cargo less the weight of the water she
    no longer pushes aside. For any other, the draft may be cargo or ballast water, so
    ``fill = (draft − empty_draft) / (full_draft − empty_draft)``. Both are clipped to 0..1.
    When a laden ship sits about as high as an empty one, the status or the draft is wrong: the lower,
    second figure is used, with a range from 0 to the first one.
    A laden ship with no usable draft is counted as full with a wide range. Returns None when the
    capacity is unknown, or when neither the draft nor ``assume_laden`` says anything.
    """
    capacity = estimate_laden_barrels_from_dwt(dwt, length_m=length_m, beam_m=beam_m)
    if capacity is None:
        return None

    hull = draft_range(own_empty_draft, own_full_draft, length_m, beam_m)
    if is_draft_physically_valid(draft_m, length_m) and hull is not None:
        basis = hull.basis
        fill = min(1.0, max(0.0, (float(draft_m) - hull.empty) / (hull.full - hull.empty)))
        if assume_laden:
            loaded = min(1.0, max(0.0, _loaded_fill(float(draft_m), hull.full, dwt, length_m, beam_m)))
            if fill <= _DOUBT_BELOW:
                return CargoEstimate(
                    barrels=round(capacity * fill, 0),
                    low=0.0,
                    high=round(capacity * max(fill, loaded), 0),
                    fill_fraction=round(fill, 3),
                    basis=LADEN_IN_DOUBT,
                )
            basis = "vessel_history" if hull.own_full else "class_drafts"
            fill = loaded
    elif assume_laden:
        fill, basis = 1.0, "full_load"
    else:
        return None

    barrels = round(capacity * fill, 0)
    rel_err = FILL_BASIS_REL_ERROR[basis]
    return CargoEstimate(
        barrels=barrels,
        low=round(barrels * (1 - rel_err), 0),
        high=round(min(capacity, barrels * (1 + rel_err)), 0),
        fill_fraction=round(fill, 3),
        basis=basis,
    )


def _laden_share(draft_m: float, limits: tuple[float, float]) -> float:
    """0 at the draft of an empty ship, 1 at a laden one, and in between where the draft does not tell."""
    ballast_max, laden_min = limits
    return min(1.0, max(0.0, (draft_m - ballast_max) / (laden_min - ballast_max)))


def estimate_cargo_moved(
    draft_before: float,
    draft_after: float,
    *,
    own_empty_draft: Optional[float],
    own_full_draft: Optional[float],
    length_m: Optional[float],
    beam_m: Optional[float],
    dwt: Optional[float],
    is_gas_carrier: bool = False,
) -> Optional[float]:
    """Barrels loaded or discharged between two drafts of a ship.

    An empty ship is deep because of ballast water, which she pumps out while she loads. So from empty to laden the
    draft changes much less than the cargo, and the cargo is what a laden ship at the deeper draft carries. When she
    was laden before as well, or empty after as well, the change of the draft is all there is to go by.
    Gas carriers are too light for that, so for them it is always the change of the draft.
    """
    by_draft = estimate_cargo_volume(length_m or 0.0, beam_m or 0.0, draft_after - draft_before)
    capacity = estimate_laden_barrels_from_dwt(dwt, length_m=length_m, beam_m=beam_m)
    limits = get_class_laden_ballast_thresholds(_effective_hull_length(length_m, beam_m))
    if capacity is None or not by_draft:
        return by_draft or None
    by_draft = min(by_draft, capacity)
    if is_gas_carrier or limits is None:
        return by_draft
    light, deep = sorted((draft_before, draft_after))
    on_board = estimate_cargo_on_board(
        deep, own_empty_draft=own_empty_draft, own_full_draft=own_full_draft, length_m=length_m, beam_m=beam_m, dwt=dwt,
        assume_laden=True,
    )
    if on_board is None:
        return by_draft
    from_empty_to_laden = _laden_share(deep, limits) * (1 - _laden_share(light, limits))
    return round(by_draft + from_empty_to_laden * max(0.0, on_board.barrels - by_draft), 0)


DWT_SOURCE_REGISTRY = "registry"
DWT_SOURCE_US_FLEET = "us_fleet_list"
DWT_SOURCE_HORMUZ_NOW = "hormuz_now"
_DWT_SOURCES_BY_IMO = (DWT_SOURCE_REGISTRY, DWT_SOURCE_US_FLEET)
DWT_SOURCE_GROSS_TONNAGE = "gross_tonnage"  # an estimate, but from the ship's registered tonnage
# Relative ± error of the deadweight itself, by where it came from.
DWT_SOURCE_SISTERS = "sister_ships"  # an estimate: the median of register ships of the same size
_DWT_REL_ERROR = {
    DWT_SOURCE_REGISTRY: 0.02,
    DWT_SOURCE_US_FLEET: 0.02,
    DWT_SOURCE_HORMUZ_NOW: 0.05,
    DWT_SOURCE_GROSS_TONNAGE: 0.10,
    DWT_SOURCE_SISTERS: 0.15,
}


def sourced_dwt(dwt: Optional[float], dwt_source: Optional[str]) -> Optional[float]:
    """The deadweight to show for one ship: None when it is only our guess from length × beam."""
    return dwt if dwt_source else None


def own_dwt(dwt: Optional[float], dwt_source: Optional[str]) -> Optional[float]:
    """`sourced_dwt` without the figure borrowed from sister ships: what is known about this very ship."""
    return None if dwt_source == DWT_SOURCE_SISTERS else sourced_dwt(dwt, dwt_source)


@dataclass(frozen=True)
class CargoWeight:
    """Tonnes of oil on board one tanker, with a ± range."""

    tonnes: float
    low: float
    high: float
    fill_fraction: float


def estimate_cargo_weight(
    draft_m: Optional[float],
    *,
    cargo_status: Optional[str],
    own_empty_draft: Optional[float],
    own_full_draft: Optional[float],
    length_m: Optional[float],
    beam_m: Optional[float],
    dwt: Optional[float],
    dwt_source: Optional[str] = None,
    is_gas_carrier: bool = False,
) -> Optional[CargoWeight]:
    """Estimate the weight of the cargo. Empty ships give 0.

    None for gas carriers (gas is so light that a full one still sits high, so drafts say little)
    and for loaded ships whose deadweight has no source.
    """
    if is_gas_carrier:
        return None
    if cargo_status == "ballast":
        return CargoWeight(0.0, 0.0, 0.0, 0.0)
    if sourced_dwt(dwt, dwt_source) is None:
        return None
    estimate = estimate_cargo_on_board(
        draft_m,
        own_empty_draft=own_empty_draft,
        own_full_draft=own_full_draft,
        length_m=length_m,
        beam_m=beam_m,
        dwt=dwt,
        assume_laden=cargo_status == "laden",
    )
    if estimate is None:
        return None
    tonnes = estimate.barrels / CRUDE_BARRELS_PER_TONNE
    dwt_error = _DWT_REL_ERROR[dwt_source]
    if estimate.basis == LADEN_IN_DOUBT:
        high = round(estimate.high / CRUDE_BARRELS_PER_TONNE * (1 + dwt_error), -2)
        return CargoWeight(round(tonnes, -2), 0.0, high, estimate.fill_fraction)
    error = math.hypot(FILL_BASIS_REL_ERROR[estimate.basis], dwt_error)
    most_it_can_carry = (tonnes / estimate.fill_fraction if estimate.fill_fraction else 0.0) * (1 + dwt_error)
    return CargoWeight(
        tonnes=round(tonnes, -2),
        low=round(tonnes * (1 - error), -2),
        high=round(min(most_it_can_carry, tonnes * (1 + error)), -2),
        fill_fraction=estimate.fill_fraction,
    )
