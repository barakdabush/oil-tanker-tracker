"""Berth/anchorage polygons for the big oil terminals that only had the 5 km radius fallback.

Also trims the Ras Tanura berth box at 26.78N so the Ju'aymah SPMs are matched to Ju'aymah
(overlapping berth polygons resolve to the lowest port id in VesselStateClassifier).

Revision ID: add_oil_terminal_zone_polygons
Revises: add_port_calls
Create Date: 2026-12-23
"""

from typing import Sequence, Union

from alembic import op

from app.utils.port_zones import MAJOR_PORT_ZONE_WKT, OIL_TERMINAL_ZONE_BOXES

revision: str = "add_oil_terminal_zone_polygons"
down_revision: Union[str, None] = "add_port_calls"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Ras Tanura berth before this migration (reaches 26.97N and covers the Ju'aymah SPMs).
_OLD_RAS_TANURA_BERTH = (
    "MULTIPOLYGON(((50.00 26.61, 50.23 26.61, 50.23 26.97, 50.00 26.97, 50.00 26.61)))"
)


def _quote(value: str) -> str:
    return value.replace("'", "''")


def upgrade() -> None:
    for name in [*OIL_TERMINAL_ZONE_BOXES, "Ras Tanura"]:
        zones = MAJOR_PORT_ZONE_WKT[name]
        op.execute(
            "UPDATE ports "
            f"SET berth_boundary = ST_GeomFromText('{zones['berth']}', 4326), "
            f"    anchorage_boundary = ST_GeomFromText('{zones['anchorage']}', 4326) "
            f"WHERE name = '{_quote(name)}'"
        )


def downgrade() -> None:
    for name in OIL_TERMINAL_ZONE_BOXES:
        op.execute(
            "UPDATE ports SET berth_boundary = NULL, anchorage_boundary = NULL "
            f"WHERE name = '{_quote(name)}'"
        )
    op.execute(
        f"UPDATE ports SET berth_boundary = ST_GeomFromText('{_OLD_RAS_TANURA_BERTH}', 4326) "
        "WHERE name = 'Ras Tanura'"
    )
