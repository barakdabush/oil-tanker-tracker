"""Keep a vessel's hull dimensions stable across feeds.

Different feeds report different length/beam for the same MMSI (AIS static messages,
aggregators, the hormuz.now snapshot). Blindly overwriting made a ~100 m coastal
tanker flip to 217 m x 34 m. Rules:

* an update that agrees with what we know refines it;
* a conflicting update is judged against the vessel's deadweight (estimated from
  length x beam): the size that fits the deadweight wins;
* with no deadweight to decide, a conflicting size is only accepted after it has
  repeated ``PERSISTENCE_REQUIRED`` times in a row (a real correction), never on a
  single message.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.utils.cargo import estimate_dwt_from_dimensions
from app.utils.mmsi_mid import is_plausible_tanker_aspect_ratio

DWT_FIT_FACTOR = 2.5
PERSISTENCE_REQUIRED = 3
LENGTH_TOL_M = 15.0
LENGTH_TOL_REL = 0.15
BEAM_TOL_M = 5.0
BEAM_TOL_REL = 0.25


@dataclass(frozen=True)
class DimensionDecision:
    accept: bool
    reason: str


def _close(a: float, b: float, tol_m: float, tol_rel: float) -> bool:
    return abs(a - b) <= max(tol_m, tol_rel * max(a, b))


def dimensions_agree(
    known_len: Optional[float],
    known_beam: Optional[float],
    new_len: Optional[float],
    new_beam: Optional[float],
) -> bool:
    if known_len and new_len and not _close(known_len, new_len, LENGTH_TOL_M, LENGTH_TOL_REL):
        return False
    if known_beam and new_beam and not _close(known_beam, new_beam, BEAM_TOL_M, BEAM_TOL_REL):
        return False
    return True


def dwt_fit(length: Optional[float], beam: Optional[float], dwt: Optional[float]) -> Optional[bool]:
    """True/False if the hull size is consistent with the deadweight, None if unknowable."""
    if not length or length <= 0 or not dwt or dwt <= 0:
        return None
    if beam and not is_plausible_tanker_aspect_ratio(length, beam):
        return False
    est = estimate_dwt_from_dimensions(length, beam)
    if est is None:
        return None
    return max(est, dwt) / min(est, dwt) <= DWT_FIT_FACTOR


def would_correct(
    known_len: Optional[float],
    known_beam: Optional[float],
    new_len: Optional[float],
    new_beam: Optional[float],
    dwt: Optional[float],
) -> bool:
    """True when the new size conflicts with the known one and fits the deadweight while the known one does not."""
    if not known_len or not new_len or dimensions_agree(known_len, known_beam, new_len, new_beam):
        return False
    return dwt_fit(new_len, new_beam, dwt) is True and dwt_fit(known_len, known_beam, dwt) is not True


class DimensionGuard:
    """Decides whether an incoming length/beam may replace the stored one."""

    def __init__(self) -> None:
        self._pending: dict[int, tuple[Optional[float], Optional[float], int]] = {}

    def evaluate(
        self,
        mmsi: int,
        known_len: Optional[float],
        known_beam: Optional[float],
        new_len: Optional[float],
        new_beam: Optional[float],
        dwt: Optional[float],
    ) -> DimensionDecision:
        if not new_len and not new_beam:
            return DimensionDecision(False, "no_new_value")
        if not known_len and not known_beam:
            return DimensionDecision(True, "first_value")
        if dimensions_agree(known_len, known_beam, new_len, new_beam):
            self._pending.pop(mmsi, None)
            return DimensionDecision(True, "agrees")

        fit_new = dwt_fit(new_len, new_beam, dwt)
        fit_known = dwt_fit(known_len, known_beam, dwt)
        if fit_new is True and fit_known is not True:
            self._pending.pop(mmsi, None)
            return DimensionDecision(True, "fits_deadweight")
        if fit_known is True and fit_new is not True and fit_new is not None:
            self._pending.pop(mmsi, None)
            return DimensionDecision(False, "known_fits_deadweight")

        prev = self._pending.get(mmsi)
        if prev and dimensions_agree(prev[0], prev[1], new_len, new_beam):
            count = prev[2] + 1
        else:
            count = 1
        if count >= PERSISTENCE_REQUIRED:
            self._pending.pop(mmsi, None)
            return DimensionDecision(True, "persistent_conflict")
        self._pending[mmsi] = (new_len, new_beam, count)
        return DimensionDecision(False, "unconfirmed_conflict")
