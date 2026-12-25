"""Results of the data checks (app/services/data_checks), one row per run of a check."""

from sqlalchemy import Boolean, Column, DateTime, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base


class DataCheckRun(Base):
    __tablename__ = "data_check_runs"

    check_name = Column(String(64), primary_key=True)
    started_at = Column(DateTime(timezone=True), primary_key=True)
    duration_ms = Column(Integer, nullable=False)
    status = Column(String(8), nullable=False)  # passed | failed | broken (it could not run, so nobody knows)
    bad_rows = Column(Integer, nullable=True)  # NULL when broken; at most MAX_BAD_ROWS
    examples = Column(JSONB, nullable=False)
    error = Column(String(300), nullable=True)
    checked_until = Column(DateTime(timezone=True), nullable=True)  # only checks of new rows: the next run starts here
    failed_in_a_row = Column(Integer, nullable=False)  # failed or broken
    passed_in_a_row = Column(Integer, nullable=False)
    failing_since = Column(DateTime(timezone=True), nullable=True)
    alarm = Column(Boolean, nullable=False)  # the check should have an open GitHub issue
