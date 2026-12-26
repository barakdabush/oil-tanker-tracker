"""An own database for these tests, on the server of TEST_DATABASE_URL (it is dropped and made again)."""

import os

import psycopg2
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401  every table
from app.config import settings
from app.database import Base

_SERVER = make_url(os.environ.get("TEST_DATABASE_URL", settings.DATABASE_URL_SYNC)).set(drivername="postgresql")
_URL = _SERVER.set(database="data_checks_test")


def _connect(url):
    conn = psycopg2.connect(url.render_as_string(hide_password=False))
    conn.autocommit = True
    return conn


@pytest.fixture(scope="session")
def _database():
    try:
        admin = _connect(_SERVER)
    except psycopg2.OperationalError as e:
        pytest.skip(f"needs a PostgreSQL server with PostGIS (TEST_DATABASE_URL): {e}")
    with admin.cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS {_URL.database} WITH (FORCE)")
        cursor.execute(f"CREATE DATABASE {_URL.database}")
    admin.close()
    conn = _connect(_URL)
    conn.cursor().execute("CREATE EXTENSION postgis")
    engine = create_engine(_URL)
    Base.metadata.create_all(engine)
    engine.dispose()
    yield conn
    conn.close()


@pytest.fixture
def db(_database, monkeypatch):
    """A cursor on empty tables; the app's own connections go to the same database."""
    monkeypatch.setattr(settings, "DATABASE_URL", _URL.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False))
    cursor = _database.cursor()
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    cursor.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
    return cursor


@pytest.fixture
async def session(db):
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        yield session
    await engine.dispose()
