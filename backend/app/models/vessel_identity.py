"""Every name and radio number (MMSI) a ship has reported, kept after its vessel row changes."""

from sqlalchemy import BigInteger, Column, DateTime, String

from app.database import Base


class VesselIdentity(Base):
    __tablename__ = "vessel_identities"

    mmsi = Column(BigInteger, primary_key=True)
    imo = Column(BigInteger, primary_key=True, index=True)  # 0 when not reported or invalid
    name = Column(String(255), primary_key=True)  # "" when not reported
    source = Column(String(8), primary_key=True)  # ais: heard by us, gfw: Global Fishing Watch
    first_seen = Column(DateTime(timezone=True), nullable=False)
    last_seen = Column(DateTime(timezone=True), nullable=False)
