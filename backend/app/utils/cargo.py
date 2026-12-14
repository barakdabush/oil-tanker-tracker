"""Cargo volume, hull-class DWT estimation, and physical draft validation utilities."""

from __future__ import annotations

import math
from typing import Optional

from app.config import settings

# ITU-R M.1371-5 AIS Message 5 encodes 255 (25.5 m) as "not available / >=25.5m" sentinel
AIS_DRAFT_SENTINEL_M = 25.4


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

    Uses the standard naval-architecture scaling law `DWT ≈ 0.045 * L^2 * B`
    calibrated across commercial tanker classes (Coastal ~5K, Handysize ~20K,
    MR ~48K, LR1 ~75K, Aframax ~115K, Suezmax ~160K, VLCC ~300K).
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

    est = 0.045 * (l_val ** 2) * b_val
    est = max(500.0, min(450_000.0, est))
    return float(round(est, -2))


def get_physical_draft_bounds(length_m: Optional[float]) -> tuple[float, float]:
    """Return `(min_draft_m, max_draft_m)` physical limits for a tanker of given hull length.

    Rejects physically impossible drafts such as 10x-divided VLCC drafts (1.91m, 2.05m)
    and the ITU-R M.1371-5 25.5m sentinel.
    """
    if length_m is None or not math.isfinite(float(length_m)) or float(length_m) <= 0:
        return (1.0, 25.3)
    l_val = float(length_m)
    if l_val >= 300.0:
        return (7.5, 23.5)
    if l_val >= 260.0:
        return (6.0, 19.5)
    if l_val >= 230.0:
        return (5.0, 17.5)
    if l_val >= 170.0:
        return (4.0, 16.0)
    if l_val >= 120.0:
        return (2.5, 13.5)
    return (1.0, 10.0)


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


def estimate_cargo_volume(length: float, beam: float, draft_change: float) -> float:
    """Estimate cargo volume in barrels using vessel dimensions and draft change.

    Formula: LBP × Beam × Δdraft × block_coefficient × density_factor
    1 cubic meter ≈ 6.29 barrels
    """
    if not length or not beam or not draft_change:
        return 0.0

    volume_m3 = abs(length) * abs(beam) * abs(draft_change) * settings.BLOCK_COEFFICIENT
    barrels = volume_m3 * 6.29  # 1 m³ ≈ 6.29 barrels of oil
    return round(barrels, 0)


# Standard crude/product tanker cargo payload factor: ~90% of DWT is cargo × 7.33 bbl/metric ton ≈ 6.6 bbl/DWT
LADEN_BARRELS_PER_DWT = 6.6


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


