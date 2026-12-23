"""Logged big-move probabilities for Brent's next session, with their outcomes.

``source`` is "live" for forecasts written before their session settled (the honest
record, never rewritten except to add the outcome) or "backtest" for the walk-forward
history, which is rebuilt daily.
"""

from sqlalchemy import Boolean, Column, Date, DateTime, Float, String, func
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base


class SpikeForecast(Base):
    __tablename__ = "spike_forecasts"

    as_of_date = Column(Date, primary_key=True)  # last settled session the forecast used
    model = Column(String(16), primary_key=True)  # "climatology" | "stage1" | "stage2"
    source = Column(String(8), primary_key=True)  # "live" | "backtest"
    target_date = Column(Date, nullable=True)  # expected next session; the actual one once scored
    threshold_pct = Column(Float, nullable=False)  # a move this size or larger counts as big
    probability = Column(Float, nullable=False)  # 0..1
    spot_close = Column(Float, nullable=True)  # close on as_of_date, the base for the move
    details = Column(JSONB, nullable=True)
    realized_move_pct = Column(Float, nullable=True)
    outcome = Column(Boolean, nullable=True)
    scored_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
