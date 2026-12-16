"""Daily data-coverage ledger: on which dates was the tracker blind (or partially blind)?"""

from sqlalchemy import Column, Date, DateTime, Float, Index, Integer, SmallInteger, String, text

from app.database import Base


class DataCoverageDaily(Base):
    __tablename__ = "data_coverage_daily"

    stat_date = Column(Date, primary_key=True)
    status = Column(String(16), nullable=False)  # ok | partial | blind
    reason = Column(String(48), nullable=True)
    positions_count = Column(Integer, nullable=False, default=0)
    distinct_vessels = Column(Integer, nullable=False, default=0)
    active_hours = Column(SmallInteger, nullable=False, default=0)  # hours of the UTC day with >=1 position
    baseline_vessels = Column(Integer, nullable=True)
    vessel_ratio = Column(Float, nullable=True)  # distinct_vessels / baseline_vessels
    port_stats_ports = Column(Integer, nullable=False, default=0)
    port_stats_source = Column(String(16), nullable=True)  # live | backfill | none
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"))

    __table_args__ = (Index("idx_data_coverage_status", "status", "stat_date"),)
