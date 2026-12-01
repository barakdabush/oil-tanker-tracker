"""Daily OHLCV bars for the deep-learning forecaster (separate from oil_prices / oil_macro_daily)."""

from sqlalchemy import Column, Date, Float, String, text
from sqlalchemy.dialects.postgresql import TIMESTAMP

from app.database import Base


class MarketBarDaily(Base):
    """One daily OHLCV bar per Yahoo Finance symbol (BZ=F, CL=F, RB=F, ^VIX, FRO, ...)."""

    __tablename__ = "market_bars_daily"

    symbol = Column(String(24), primary_key=True)
    bar_date = Column(Date, primary_key=True)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float, nullable=False)
    volume = Column(Float)
    fetched_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))
