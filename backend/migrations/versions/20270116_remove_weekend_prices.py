"""Delete the daily prices that are stored on a Saturday or Sunday, when the market is closed.

THIS DELETES DATA. The rows are kept in data_repair_undo and the downgrade puts them back. They held the first
quote of Sunday evening, not a close (app.utils.price_day stops new ones). oil_prices has five of them, from
22 November to 20 December 2026; the other two tables were filled by the same mistake.

Exchange rates (symbols that end in =X) are different: their day starts at midnight in London, which in summer is
Sunday in UTC. Those Sunday rows are the real prices of Monday, and stay.

Revision ID: remove_weekend_prices
Revises: add_port_presence_waits
Create Date: 2026-12-27
"""

import logging
from typing import Sequence, Union

from alembic import op

revision: str = "remove_weekend_prices"
down_revision: Union[str, None] = "add_port_presence_waits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_MIDNIGHT_AFTER = "(bar_date + 1)::timestamp AT TIME ZONE"
_REAL_MONDAY = (
    f"(symbol LIKE '%=X' AND extract(isodow FROM bar_date) = 7 "
    f"AND {_MIDNIGHT_AFTER} 'Europe/London' <> {_MIDNIGHT_AFTER} 'UTC')"
)

# table -> (key of a row in data_repair_undo, rows to delete)
_TABLES = {
    "oil_prices": ("price_date::text", "extract(isodow FROM price_date) > 5"),
    "oil_macro_daily": ("date::text", "extract(isodow FROM date) > 5"),
    "market_bars_daily": (
        "symbol || '|' || bar_date::text", f"extract(isodow FROM bar_date) > 5 AND NOT {_REAL_MONDAY}"
    ),
}


def upgrade() -> None:
    for table, (key, weekend) in _TABLES.items():
        op.execute(f"""
            WITH deleted AS (DELETE FROM {table} WHERE {weekend} RETURNING *)
            INSERT INTO data_repair_undo (table_name, row_key, old_values)
            SELECT '{table}', {key}, to_jsonb(deleted) FROM deleted
            ON CONFLICT (table_name, row_key) DO UPDATE SET old_values = EXCLUDED.old_values
        """)
        if not op.get_context().as_sql:
            kept = op.get_bind().exec_driver_sql(
                f"SELECT count(*) FROM data_repair_undo WHERE table_name = '{table}'"
            ).scalar()
            logger.info("Prices of a closed market deleted from %s: %s rows", table, kept)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"""
            INSERT INTO {table} SELECT old.* FROM data_repair_undo u,
                jsonb_populate_record(NULL::{table}, u.old_values) old
            WHERE u.table_name = '{table}' ON CONFLICT DO NOTHING
        """)
        op.execute(f"DELETE FROM data_repair_undo WHERE table_name = '{table}'")
