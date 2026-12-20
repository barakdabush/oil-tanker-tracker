"""Snapshots of the global oil-on-water estimate (app/utils/oil_on_water.py)."""

from sqlalchemy import Column, DateTime, Float, Integer
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base


class OilOnWaterSnapshot(Base):
    __tablename__ = "oil_on_water_snapshots"

    time = Column(DateTime(timezone=True), primary_key=True)
    total_bbl = Column(Float, nullable=False)
    low_bbl = Column(Float, nullable=False)
    high_bbl = Column(Float, nullable=False)
    ships_counted = Column(Integer, nullable=False)
    ships_live = Column(Integer, nullable=False)
    ships_carried = Column(Integer, nullable=False)
    ships_expired = Column(Integer, nullable=False)
    untracked_extrapolated_bbl = Column(Float, nullable=False, default=0.0)
    detail = Column(JSONB, nullable=False)  # OilOnWaterEstimate.as_dict(): breakdowns, shares
