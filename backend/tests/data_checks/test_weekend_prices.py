"""The migration that deletes prices of a closed market, on a real PostgreSQL."""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from app.config import settings

_FILE = Path(__file__).parents[2] / "migrations/versions/20270116_remove_weekend_prices.py"
_TABLES = {"oil_prices": "price_date", "oil_macro_daily": "date", "market_bars_daily": "symbol, bar_date"}


@pytest.fixture
def migration(db):
    spec = importlib.util.spec_from_file_location("remove_weekend_prices", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine(settings.DATABASE_URL.replace("+asyncpg", ""))

    def run(direction):
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            getattr(module, direction)()

    yield run
    engine.dispose()


def _stored(db) -> dict[str, list]:
    rows = {}
    for table, order in _TABLES.items():
        db.execute(f"SELECT * FROM {table} ORDER BY {order}")
        rows[table] = db.fetchall()
    return rows


def test_only_prices_of_a_closed_market_go_and_the_downgrade_returns_them(db, migration):
    db.execute("INSERT INTO oil_prices (price_date, brent_close_usd, wti_close_usd) VALUES "
               "('2026-12-18', 90.02, 82), ('2026-12-20', 88.27, 81.1), ('2026-12-21', 90.61, 83)")
    db.execute("INSERT INTO oil_macro_daily (date, natgas_close, gulf_hurricane_risk) VALUES "
               "('2026-12-18', 3, 0), ('2026-12-20', 3.1, 12.5)")
    db.execute("INSERT INTO market_bars_daily (symbol, bar_date, open, close) VALUES "
               "('BZ=F', '2026-12-18', 89, 90.02), ('BZ=F', '2026-12-20', 88, 88.27), ('CAD=X', '2026-12-20', 1.4, 1.41), "
               # Midnight in London on a summer Monday, also on the first and not on the last Sunday of summer time
               "('CAD=X', '2026-07-05', 1.4, 1.41), ('CAD=X', '2026-03-29', 1.4, 1.41), ('CAD=X', '2026-10-25', 1.4, 1.41)")
    before = _stored(db)

    migration("upgrade")
    after = _stored(db)
    assert [str(row[0]) for row in after["oil_prices"]] == ["2026-12-18", "2026-12-21"]
    assert [str(row[0]) for row in after["oil_macro_daily"]] == ["2026-12-18"]
    assert [(row[0], str(row[1])) for row in after["market_bars_daily"]] == [
        ("BZ=F", "2026-12-18"), ("CAD=X", "2026-03-29"), ("CAD=X", "2026-07-05"),
    ]

    migration("downgrade")
    assert _stored(db) == before
    db.execute("SELECT count(*) FROM data_repair_undo")
    assert db.fetchone() == (0,)
