"""Lines for 21 chokepoints, and tables for the ships that pass them.

Adds only: `chokepoint_transits`, the old polygons and the old gate lines stay as they are.

Each line runs from coast to coast (the one of the Cape ends in the open sea) and is drawn so that a ship
that goes "in" crosses to its left. `portwatch_id` is the id at IMF PortWatch; the Great Belt has none.

Revision ID: add_chokepoint_passages
Revises: add_vessel_draft_history
Create Date: 2026-12-26 21:00:00.000000
"""

from typing import NamedTuple, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_chokepoint_passages"
down_revision: Union[str, None] = "add_vessel_draft_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


class _Chokepoint(NamedTuple):
    name: str
    region: str
    line: str  # lon lat
    inward: str
    outward: str
    oil_reason: str
    portwatch_id: Optional[str]


# Already in the table
_KNOWN = (
    _Chokepoint(
        "Strait of Hormuz", "Persian Gulf", "56.30 26.10, 56.36 26.30, 56.40 26.85, 56.38 27.18",
        "into the Gulf", "out of the Gulf",
        "The only way out for the oil of Iran, Iraq, Kuwait, Qatar and most of the Emirates and Saudi Arabia",
        "chokepoint6",
    ),
    _Chokepoint(
        "Strait of Malacca", "Southeast Asia", "102.33 2.27, 101.90 1.43",
        "to East Asia", "to the Indian Ocean", "The short way for Gulf oil to China, Japan and Korea", "chokepoint5",
    ),
    _Chokepoint(
        "Suez Canal", "Egypt", "32.05 30.70, 32.60 30.70",
        "to the Mediterranean", "to the Red Sea", "The short way between the Gulf and Europe", "chokepoint1",
    ),
    _Chokepoint(
        "Bab el-Mandeb", "Red Sea", "43.20 12.46, 43.52 12.72",
        "into the Red Sea", "out of the Red Sea", "The southern door of the way through Suez", "chokepoint4",
    ),
    _Chokepoint(
        "Turkish Straits (Bosporus)", "Turkey", "28.94 41.03, 29.10 41.03",
        "into the Black Sea", "out of the Black Sea", "The only way out for Russian and Kazakh oil from the Black Sea",
        "chokepoint3",
    ),
    _Chokepoint(
        "Cape of Good Hope", "South Africa", "19.0 -34.30, 19.0 -42.0",
        "to the Indian Ocean", "to the Atlantic", "The long way around Africa, used when Suez is not safe", "chokepoint7",
    ),
    _Chokepoint(
        "Panama Canal", "Central America", "-80.15 9.02, -79.42 9.27",
        "to the Atlantic", "to the Pacific", "The short way for US fuel and gas to Asia and South America", "chokepoint2",
    ),
)

_NEW = (
    _Chokepoint(
        "Great Belt", "Scandinavia", "11.28 55.35, 10.72 55.33",
        "into the Baltic", "out of the Baltic", "The deep way for Russian oil out of the Baltic", None,
    ),
    _Chokepoint(
        "Oresund", "Scandinavia", "13.10 55.45, 12.20 55.45",
        "into the Baltic", "out of the Baltic", "The shallow way into the Baltic, for small tankers", "chokepoint10",
    ),
    _Chokepoint(
        "Dover Strait", "English Channel", "1.30 51.17, 1.66 50.84",
        "into the North Sea", "out of the North Sea", "The way to Rotterdam and Antwerp, and out for Baltic oil",
        "chokepoint9",
    ),
    _Chokepoint(
        "Strait of Gibraltar", "Mediterranean", "-5.56 36.10, -5.46 35.86",
        "into the Mediterranean", "out of the Mediterranean", "The western door of the Mediterranean", "chokepoint8",
    ),
    _Chokepoint(
        "Korea Strait", "East Asia", "129.05 35.20, 129.45 34.65, 129.25 34.12, 129.72 33.80, 129.95 33.45",
        "to the Sea of Japan", "to the East China Sea", "The way to Korean refineries, and for Russian Pacific oil",
        "chokepoint12",
    ),
    _Chokepoint(
        "Taiwan Strait", "East Asia", "119.72 25.55, 121.10 25.00",
        "to the north", "to the south", "The way along the coast to the ports of China", "chokepoint11",
    ),
    _Chokepoint(
        "Bohai Strait", "East Asia", "120.80 37.78, 121.15 38.78",
        "into the Bohai Sea", "out of the Bohai Sea", "The way to the refineries and oil fields of northern China",
        "chokepoint17",
    ),
    _Chokepoint(
        "Luzon Strait", "East Asia", "122.12 18.30, 121.97 20.42, 120.84 22.10",
        "into the South China Sea", "to the Pacific", "The way for Gulf oil to Japan, east of Taiwan", "chokepoint14",
    ),
    _Chokepoint(
        "Yucatan Channel", "Gulf of Mexico", "-86.88 21.25, -84.90 21.87",
        "into the Gulf of Mexico", "out of the Gulf of Mexico", "A door for US and Mexican oil exports",
        "chokepoint22",
    ),
    _Chokepoint(
        "Sunda Strait", "Southeast Asia", "105.74 -5.84, 106.03 -5.92",
        "into the Java Sea", "to the Indian Ocean", "A way around Malacca, for ships that are not too deep", "chokepoint19",
    ),
    _Chokepoint(
        "Lombok Strait", "Southeast Asia", "115.66 -8.38, 116.10 -8.40",
        "to the north", "to the Indian Ocean", "The way around Malacca for the largest tankers", "chokepoint15",
    ),
    _Chokepoint(
        "Makassar Strait", "Southeast Asia", "118.92 1.04, 119.88 0.25",
        "to the north", "to the south", "Goes on from Lombok to East Asia", "chokepoint20",
    ),
    _Chokepoint(
        "Mindoro Strait", "Southeast Asia", "120.15 12.10, 120.98 12.48",
        "into the South China Sea", "into the Sulu Sea", "A way from Indonesia to East Asia", "chokepoint27",
    ),
    _Chokepoint(
        "Tsugaru Strait", "East Asia", "140.36 41.20, 140.20 41.45",
        "into the Sea of Japan", "to the Pacific", "Fuel for northern Japan, and Russian Pacific oil", "chokepoint13",
    ),
)

_SET_LINE = """
    passage_line = ST_GeomFromText(:line, 4326), inward_label = :inward, outward_label = :outward,
    oil_reason = :oil_reason, portwatch_id = :portwatch_id
"""


def _values(chokepoint: _Chokepoint) -> dict:
    return {**chokepoint._asdict(), "line": f"LINESTRING({chokepoint.line})"}


def upgrade() -> None:
    op.execute("""
        ALTER TABLE chokepoints
            ADD COLUMN IF NOT EXISTS passage_line geometry(LINESTRING, 4326),
            ADD COLUMN IF NOT EXISTS inward_label VARCHAR(64),
            ADD COLUMN IF NOT EXISTS outward_label VARCHAR(64),
            ADD COLUMN IF NOT EXISTS oil_reason VARCHAR(200),
            ADD COLUMN IF NOT EXISTS portwatch_id VARCHAR(32)
    """)
    connection = op.get_bind()
    for chokepoint in _KNOWN:
        connection.execute(sa.text(f"UPDATE chokepoints SET {_SET_LINE} WHERE name = :name"), _values(chokepoint))
    for chokepoint in _NEW:
        connection.execute(
            sa.text("""
                INSERT INTO chokepoints (name, region, passage_line, inward_label, outward_label, oil_reason, portwatch_id)
                VALUES (:name, :region, ST_GeomFromText(:line, 4326), :inward, :outward, :oil_reason, :portwatch_id)
            """),
            _values(chokepoint),
        )
    op.execute("""
        CREATE TABLE IF NOT EXISTS chokepoint_passages (
            id BIGSERIAL PRIMARY KEY,
            chokepoint_id INTEGER NOT NULL REFERENCES chokepoints(id),
            mmsi BIGINT NOT NULL REFERENCES vessels(mmsi) ON DELETE CASCADE,
            passed_at TIMESTAMPTZ NOT NULL,
            inward BOOLEAN NOT NULL,
            silence_hours DOUBLE PRECISION NOT NULL,
            draft DOUBLE PRECISION,
            cargo_status VARCHAR(20) NOT NULL,
            estimated_barrels DOUBLE PRECISION,
            CONSTRAINT uq_chokepoint_passage UNIQUE (chokepoint_id, mmsi, passed_at)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_chokepoint_passages_passed_at ON chokepoint_passages (passed_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chokepoint_passages_mmsi ON chokepoint_passages (mmsi)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS chokepoint_hearing_daily (
            chokepoint_id INTEGER NOT NULL REFERENCES chokepoints(id),
            day DATE NOT NULL,
            tankers_heard INTEGER NOT NULL,
            PRIMARY KEY (chokepoint_id, day)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS chokepoint_hearing_daily")
    op.execute("DROP TABLE IF EXISTS chokepoint_passages")
    connection = op.get_bind()
    for chokepoint in _NEW:
        connection.execute(sa.text("DELETE FROM chokepoints WHERE name = :name"), {"name": chokepoint.name})
    op.execute("""
        ALTER TABLE chokepoints
            DROP COLUMN IF EXISTS passage_line,
            DROP COLUMN IF EXISTS inward_label,
            DROP COLUMN IF EXISTS outward_label,
            DROP COLUMN IF EXISTS oil_reason,
            DROP COLUMN IF EXISTS portwatch_id
    """)
