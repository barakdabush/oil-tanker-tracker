"""Map ports to IMF PortWatch ports and store PortWatch daily tanker volumes.

Adds `ports.portwatch_portid` and the `portwatch_port_daily` table. The mapping was
reviewed by hand: nearest PortWatch port, except where the nearest one is a different
facility (Singapore -> main port, Yanbu -> King Fahd oil terminal, Istanbul / Marmara ->
Istanbul). No PortWatch counterpart: Forcados, Louisiana Offshore Oil Port, Shinas.

Revision ID: add_portwatch_port_daily
Revises: recalculate_cargo_event_barrels
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text


revision: str = "add_portwatch_port_daily"
down_revision: Union[str, None] = "recalculate_cargo_event_barrels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Our port name -> PortWatch portid
PORTWATCH_PORTID_BY_NAME = {
    'Ain Sukhna': 'port828',
    'Ajman': 'port13',
    'Aktau': 'port16',
    'Algeciras': 'port31',
    'Amsterdam': 'port45',
    'Angra dos Reis': 'port2050',
    'Antwerp': 'port57',
    'Augusta': 'port80',
    'Balboa': 'port101',
    'Bandar Abbas': 'port107',
    'Basra Oil Terminal': 'port2479',
    'Bonny': 'port155',
    'Cayo Arcas': 'port2509',
    'Chiba': 'port239',
    'Corpus Christi': 'port264',
    'Cristobal': 'port1037',
    'Dalian': 'port273',
    'Das Island': 'port2237',
    'Escravos': 'port2076',
    'Fujairah': 'port362',
    'Hamriyah': 'port22',
    'Hong Kong': 'port474',
    'Houston': 'port481',
    'Istanbul / Marmara': 'port504',
    'Jebel Ali': 'port744',
    'Jose': 'port524',
    "Ju'aymah": 'port526',
    'Kharg Island': 'port2164',
    'Khor al Fakkan': 'port561',
    'Kozmino': 'port1374',
    'Le Havre': 'port985',
    'Long Beach': 'port664',
    'Luanda': 'port665',
    'Maracaibo': 'port703',
    'Mersin': 'port735',
    'Milford Haven': 'port740',
    'Mina Al Ahmadi': 'port743',
    'Mina Saqr (Ras Al Khaimah)': 'port747',
    'Mina Zayed (Abu Dhabi)': 'port5',
    'Mongstad': 'port760',
    'Mumbai (JNPT)': 'port776',
    'Murmansk': 'port779',
    'Muscat': 'port745',
    'Ningbo-Zhoushan': 'port824',
    'Novorossiysk': 'port833',
    'Paradip': 'port883',
    'Pengerang': 'port2189',
    'Port Arthur': 'port933',
    'Port Khalid (Sharjah)': 'port72',
    'Port Rashid (Dubai)': 'port306',
    'Primorsk': 'port1020',
    'Qingdao': 'port1069',
    'Ras Tanura': 'port1091',
    'Rotterdam': 'port1114',
    'Ruwais': 'port512',
    'Sidi Kerir': 'port2129',
    'Sines': 'port1200',
    'Singapore': 'port1201',
    'Skikda': 'port969',
    'Sohar': 'port988',
    'Sullom Voe': 'port2069',
    'São Sebastião': 'port1162',
    'Trieste': 'port1318',
    'Ulsan': 'port1338',
    'Ust-Luga': 'port1095',
    'Vadinar': 'port1199',
    'Valdez': 'port1241',
    'Wilhelmshaven': 'port1396',
    'Yanbu': 'port570',
    'Yeosu': 'port2033',
    'Yokohama': 'port1417',
}


def upgrade() -> None:
    op.add_column("ports", sa.Column("portwatch_portid", sa.String(length=32), nullable=True))
    op.create_table(
        "portwatch_port_daily",
        sa.Column("portid", sa.String(length=32), primary_key=True),
        sa.Column("date", sa.Date(), primary_key=True),
        sa.Column("portname", sa.String(length=128), nullable=False),
        sa.Column("portcalls_tanker", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("import_tanker_t", sa.Float(), nullable=False, server_default="0"),
        sa.Column("export_tanker_t", sa.Float(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )
    conn = op.get_bind()
    for name, portid in PORTWATCH_PORTID_BY_NAME.items():
        conn.execute(
            text("UPDATE ports SET portwatch_portid = :portid WHERE name = :name"),
            {"portid": portid, "name": name},
        )


def downgrade() -> None:
    op.drop_table("portwatch_port_daily")
    op.drop_column("ports", "portwatch_portid")
