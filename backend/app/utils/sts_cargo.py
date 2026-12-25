"""Estimate whether oil moved between two tankers, from how their drafts changed."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from app.config import settings
from app.types.sts import CargoAssessment
from app.utils.cargo import estimate_cargo_volume, estimate_laden_barrels_from_dwt


def _moved(change: Optional[float]) -> bool:
    return change is not None and abs(change) >= settings.STS_MIN_DRAFT_CHANGE_M


def _barrels(vessels: list, changes: list[Optional[float]], shares: Sequence[Optional[float]]) -> Optional[float]:
    """Mean of what each changed hull implies, capped at what the smaller ship can carry."""
    estimates = [
        estimate_cargo_volume(v.length, v.beam, change) * share
        for v, change, share in zip(vessels, changes, shares)
        if share and _moved(change) and v.length and v.beam
    ]
    if not estimates:
        return None
    capacities = [
        c for c in (estimate_laden_barrels_from_dwt(v.dwt, v.length, v.beam) for v in vessels) if c
    ]
    mean = sum(estimates) / len(estimates)
    return round(min([mean, *capacities]), 0)


def assess_cargo(
    vessel_a, vessel_b, change_a: Optional[float], change_b: Optional[float], shares: Sequence[Optional[float]] = (1.0, 1.0)
) -> CargoAssessment:
    """``change_*`` is draft after minus draft before, in metres; None when unreported.

    ``shares`` says which part of each change belongs to this meeting; None when unknown.

    Drafts are typed in by the crew, so "no change" is not proof that nothing moved.
    """
    vessels, changes = [vessel_a, vessel_b], [change_a, change_b]
    opposite = _moved(change_a) and _moved(change_b) and change_a * change_b < 0
    sizes = [v.dwt for v in vessels if v.dwt]
    small_partner = bool(sizes) and min(sizes) <= settings.STS_SUPPLY_CRAFT_MAX_DWT

    if opposite:
        transfer = "confirmed"
    elif small_partner:
        return CargoAssessment("unlikely")  # bunker barge or supply visit
    elif _moved(change_a) != _moved(change_b):
        transfer = "possible"
    else:
        return CargoAssessment("unknown")

    giver = vessel_a if (_moved(change_a) and change_a < 0) or (_moved(change_b) and change_b > 0) else vessel_b
    return CargoAssessment(transfer, giver.mmsi, _barrels(vessels, changes, shares))
