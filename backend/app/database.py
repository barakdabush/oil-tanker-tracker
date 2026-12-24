"""Database connection and session management."""

import logging
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger(__name__)

# A PostgreSQL connection keeps building up its own memory for as long as it is
# open, so reopen them; the app otherwise holds the same ones for days
CONNECTION_MAX_AGE_SECONDS = 30 * 60

# Kept open per service when unused. Each holds up to 180 MB on a 3.7 GB server,
# so the ones a busy moment needs on top are closed again after use
IDLE_CONNECTIONS = 5
MAX_CONNECTIONS = 30

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_size=IDLE_CONNECTIONS,
    max_overflow=MAX_CONNECTIONS - IDLE_CONNECTIONS,
    pool_recycle=CONNECTION_MAX_AGE_SECONDS,
)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    """Dependency that yields an async database session."""
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
