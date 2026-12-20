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


class OilFlowEstimate(Base):
    """Barrels moved per day (app/utils/oil_flow.py): global flow plus observed daily series."""

    __tablename__ = "oil_flow_estimates"

    time = Column(DateTime(timezone=True), primary_key=True)
    flow_bbl_d = Column(Float, nullable=True)        # None until enough well-observed ships
    flow_low_bbl_d = Column(Float, nullable=True)
    flow_high_bbl_d = Column(Float, nullable=True)
    turnover_per_day = Column(Float, nullable=True)
    well_observed_ships = Column(Integer, nullable=False)
    observed_loads_bbl_d = Column(Float, nullable=False)
    detail = Column(JSONB, nullable=False)           # FlowEstimate.as_dict() + "days" series
