"""Recalculate cargo_events barrels with the oil-density correction.

Earlier versions treated the seawater a hull pushes aside as if it were oil, which
undercounted barrels by about 16-25%. This recomputes every event from its stored
draft change and the vessel's dimensions, using the same formula as
`app.utils.cargo.estimate_cargo_volume`, and caps it at the ship's full-load
capacity as `CargoDetector` now does.

Idempotent: it always recomputes from draft_change, never from the old value.

Revision ID: recalculate_cargo_event_barrels
Revises: statement_quote_key_reextract
Create Date: 2026-12-21
"""

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = "recalculate_cargo_event_barrels"
down_revision: Union[str, None] = "statement_quote_key_reextract"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Must stay identical to app.utils.cargo and settings.BLOCK_COEFFICIENT
BLOCK_COEFFICIENT = 0.85
SEAWATER_DENSITY = 1.025
CRUDE_DENSITY = 0.86
PRODUCT_DENSITY = 0.80
CRUDE_CARRIER_MIN_LENGTH_M = 230.0
BARRELS_PER_M3 = 6.2898
LADEN_BARRELS_PER_DWT = 6.6


def upgrade() -> None:
    # Every parameter is cast: migrations run on asyncpg, which sends typed binds, and a
    # CASE whose branches are all untyped parameters resolves to text ("double / text").
    op.get_bind().execute(
        text("""
            WITH dims AS (
                SELECT ce.id,
                       GREATEST(ABS(v.length), ABS(COALESCE(v.beam, 0))) AS hull_len,
                       ABS(v.length) * ABS(v.beam) * ABS(ce.draft_change)
                           * CAST(:cb AS double precision) * CAST(:sw AS double precision) AS cargo_tonnes,
                       COALESCE(
                           NULLIF(v.dwt, 0),
                           -- DWT ≈ 0.045 × L² × B, as in estimate_dwt_from_dimensions
                           0.045 * POWER(GREATEST(ABS(v.length), ABS(v.beam)), 2)
                               * LEAST(ABS(v.length), ABS(v.beam))
                       ) * CAST(:bbl_per_dwt AS double precision) AS capacity_bbl
                FROM cargo_events ce
                JOIN vessels v ON v.mmsi = ce.mmsi
                WHERE ce.draft_change IS NOT NULL
                  AND v.length > 0 AND v.beam > 0
            )
            UPDATE cargo_events ce
            SET estimated_volume_barrels = ROUND(LEAST(
                    d.cargo_tonnes
                        / CASE WHEN d.hull_len >= CAST(:crude_len AS double precision) THEN CAST(:crude AS double precision) ELSE CAST(:product AS double precision) END
                        * CAST(:bbl_m3 AS double precision),
                    d.capacity_bbl
                )::numeric)
            FROM dims d
            WHERE ce.id = d.id
        """),
        {
            "cb": BLOCK_COEFFICIENT,
            "sw": SEAWATER_DENSITY,
            "crude": CRUDE_DENSITY,
            "product": PRODUCT_DENSITY,
            "crude_len": CRUDE_CARRIER_MIN_LENGTH_M,
            "bbl_m3": BARRELS_PER_M3,
            "bbl_per_dwt": LADEN_BARRELS_PER_DWT,
        },
    )


def downgrade() -> None:
    # The old (undercounted) values are not worth restoring.
    pass
