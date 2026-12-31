"""The cargo on board one stored ship, the same on every screen."""

from __future__ import annotations

from typing import Optional

from app.utils.cargo import CargoWeight, estimate_cargo_weight
from app.utils.gas_carriers import gas_carrier_reason


def is_gas_carrier(vessel) -> bool:
    return bool(vessel.is_gas_carrier) or (
        gas_carrier_reason(vessel.name, vessel.length, vessel.beam, vessel.max_draft) is not None
    )


def cargo_weight(vessel) -> Optional[CargoWeight]:
    return estimate_cargo_weight(
        vessel.draft,
        cargo_status=vessel.cargo_status,
        own_empty_draft=vessel.own_empty_draft,
        own_full_draft=vessel.own_full_draft,
        length_m=vessel.length,
        beam_m=vessel.beam,
        dwt=vessel.dwt,
        dwt_source=vessel.dwt_source,
        is_gas_carrier=is_gas_carrier(vessel),
    )
