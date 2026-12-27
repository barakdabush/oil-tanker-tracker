"""The daily register job and the feed writes, on a real database."""

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services import vessel_registry_fetcher as fetcher
from app.services.vessel_writer import _vessel_upsert

REGISTER = [
    "imo,deadweight,gross_tonnage,ship_type,length,beam\n",
    *(f"900000{i},50000,,Oil Products Tanker,183,32\n" for i in range(3)),
    "9100000,,,Oil Products Tanker,,\n",  # Our ship: a type, no tonnage
]


async def test_job_borrows_a_deadweight_and_only_a_feeds_own_figure_replaces_it(db, monkeypatch):
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    monkeypatch.setattr(fetcher, "async_session", lambda: AsyncSession(engine))

    async def download(self, url, read_lines):
        return read_lines(REGISTER if url == fetcher.REGISTRY_CSV_URL else ["IMO NUMBER,Deadweight Tons\n"])

    monkeypatch.setattr(fetcher.VesselRegistryFetcher, "_download", download)
    db.execute("INSERT INTO vessels (mmsi, imo, name, length, beam) VALUES (311000001, 9100000, 'ATLAS', 183, 32)")

    def stored():
        db.execute("SELECT dwt, dwt_source FROM vessels WHERE mmsi = 311000001")
        return db.fetchone()

    async def feed(**values):
        row = {"mmsi": 311000001, **values}
        async with AsyncSession(engine) as session:
            await session.execute(_vessel_upsert([row], set(row)))
            await session.commit()

    await fetcher.VesselRegistryFetcher().fetch_and_store()
    assert stored() == (50_000, "sister_ships")

    await feed(dwt=40_000.0)  # A guess without a source
    assert stored() == (50_000, "sister_ships")

    await feed(dwt=47_300.0, dwt_source="hormuz_now")
    assert stored() == (47_300, "hormuz_now")
    await engine.dispose()
