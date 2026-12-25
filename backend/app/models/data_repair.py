"""Progress and old values of one-time repairs of stored data."""

from sqlalchemy import Column, DateTime, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base


class DataRepair(Base):
    """A finished part of a repair, so that it is done exactly once and continues after a restart."""

    __tablename__ = "data_repairs"

    name = Column(String(32), primary_key=True)
    part = Column(String(64), primary_key=True)
    rows_changed = Column(Integer, nullable=False)
    done_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class DataRepairUndo(Base):
    """What a row held before its first repair, where that cannot be worked out from the new value."""

    __tablename__ = "data_repair_undo"

    table_name = Column(String(32), primary_key=True)
    row_key = Column(String(80), primary_key=True)
    old_values = Column(JSONB, nullable=False)
