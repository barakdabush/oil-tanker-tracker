"""Which parts of a one-time repair of stored data are finished, so that it continues after a restart."""

from sqlalchemy import Column, DateTime, Integer, String

from app.database import Base


class DataRepair(Base):
    __tablename__ = "data_repairs"

    name = Column(String(32), primary_key=True)
    part = Column(String(40), primary_key=True)
    rows_changed = Column(Integer, nullable=False)
    done_at = Column(DateTime(timezone=True), nullable=False)
